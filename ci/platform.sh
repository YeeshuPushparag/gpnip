#!/usr/bin/env bash
# Terraform for the stacks that Jenkins manages, run by its manual jobs. GPNIP_STACK says
# which: terraform/platform (Kafka, the default), terraform/airflow or terraform/generator.
#   bash ci/platform.sh plan plan|apply|public|destroy
#                                show what would change; save it as tfplan if anything would
#   bash ci/platform.sh run      carry out exactly the saved plan
#
# Terraform runs from its official image, so nothing is installed on the server. It
# starts with the server's role and switches to gpnip-terraform-platform (ADR 0021).
set -euo pipefail
cd "$(dirname "$0")/.."

TERRAFORM_IMAGE="hashicorp/terraform:1.14.9"
STACK="${GPNIP_STACK:-terraform/platform}"

case "$STACK" in
terraform/platform) NAME="Kafka" ;;
terraform/airflow) NAME="Airflow" ;;
terraform/generator) NAME="The generator server" ;;
*)
    echo "error: unknown stack '$STACK'" >&2
    exit 2
    ;;
esac

account() {
    aws sts get-caller-identity --query Account --output text
}

# --network host: the container needs the server's own address to read its role.
# --user: files stay owned by Jenkins, so it can clean the workspace.
# The whole project is visible, because the Airflow stack uploads airflow/dags.
terraform() {
    docker run --rm --network host --user "$(id -u):$(id -g)" \
        -e HOME=/tmp -e TF_IN_AUTOMATION=1 -e TF_INPUT=0 \
        -e TF_VAR_platform_role_arn="$ROLE_ARN" \
        -v "$PWD":/project -w "/project/$STACK" \
        "$TERRAFORM_IMAGE" "$@"
}

prepare() {
    local account_id
    account_id="$(account)"
    ROLE_ARN="arn:aws:iam::${account_id}:role/gpnip-terraform-platform"

    # The repository is public, so the account id is filled in here.
    sed "s/<account id>/${account_id}/" "$STACK/backend.hcl.example" >"$STACK/backend.hcl"
}

has_cluster() {
    local resources
    resources="$(terraform state list)"
    grep -qx 'aws_msk_cluster.this' <<<"$resources"
}

plan() {
    local options=()

    case "$1" in
    plan | apply) ;;
    public) options=(-var public_access=true) ;;
    destroy) options=(-destroy) ;;
    *)
        echo "error: unknown action '$1' (plan, apply, public or destroy)" >&2
        exit 2
        ;;
    esac

    # Only what is on main may change AWS, whatever branch the job was pointed at.
    if [ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ]; then
        echo "error: this job runs only the latest commit of main" >&2
        exit 1
    fi

    prepare
    rm -f "$STACK/tfplan" "$STACK/plan.txt" "$STACK/summary.txt"
    terraform init -no-color -backend-config=backend.hcl
    terraform validate -no-color

    # AWS turns public access on only for a cluster that is already there.
    if [ "$1" = public ] && [ "$NAME" != Kafka ]; then
        echo "error: 'public' is only for Kafka" >&2
        exit 2
    fi

    if [ "$1" = public ] && ! has_cluster; then
        echo "error: there is no Kafka cluster yet. Run this job with ACTION = apply first." >&2
        exit 1
    fi

    # Exit code 0: nothing to change. 1: error. 2: there are changes.
    local code=0
    terraform plan -no-color -detailed-exitcode -out=tfplan \
        ${options[@]+"${options[@]}"} | tee "$STACK/plan.txt" || code=$?

    case "$code" in
    0)
        rm -f "$STACK/tfplan"
        echo "Nothing to change."
        ;;
    2)
        # The line "Plan: 9 to add, 0 to change, 0 to destroy." for the approval.
        grep '^Plan:' "$STACK/plan.txt" >"$STACK/summary.txt" ||
            echo "Only output values change." >"$STACK/summary.txt"
        ;;
    *)
        rm -f "$STACK/tfplan"
        exit "$code"
        ;;
    esac
}

run() {
    if [ ! -f "$STACK/tfplan" ]; then
        echo "error: there is no saved plan to run" >&2
        exit 1
    fi

    prepare
    # A saved plan is refused if the real state changed after it was made.
    terraform apply -no-color tfplan
    rm -f "$STACK/tfplan"

    if [ -n "$(terraform state list)" ]; then
        # Changing the access gives the brokers new addresses, which are known only
        # afterwards. This reads them into the state and changes nothing in AWS.
        terraform apply -no-color -refresh-only -auto-approve >/dev/null
        echo
        terraform output -no-color
        echo "$NAME is billed by the hour until you run this job with ACTION = destroy."
    else
        echo "Everything in this stack is gone. $NAME is no longer billed."
    fi
}

case "${1:-}" in
plan) plan "${2:-}" ;;
run) run ;;
*)
    echo "usage: bash ci/platform.sh plan plan|apply|public|destroy, or: run" >&2
    exit 2
    ;;
esac
