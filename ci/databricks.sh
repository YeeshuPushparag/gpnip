#!/usr/bin/env bash
# Deploys the bundle in databricks/ to the Databricks workspace.
#   bash ci/databricks.sh plan     show what a deployment would change; change nothing
#   bash ci/databricks.sh bind     once: take over the pipeline and jobs that exist already
#   bash ci/databricks.sh deploy   deploy the saved plan, or make one first
#
# Needs DATABRICKS_HOST and DATABRICKS_TOKEN (Jenkins credentials). Everything else is
# looked up: the bucket from the AWS account, the Kafka addresses from the running cluster.
# The Databricks CLI is downloaded once, checked, and kept in Jenkins' own folder.
set -euo pipefail
cd "$(dirname "$0")/.."

CLI_VERSION="1.33.0"
CLI="$HOME/.cache/gpnip/databricks-$CLI_VERSION/databricks"
CLUSTER="gpnip-kafka"
# In the project root: everything inside databricks/ is uploaded.
PLAN="databricks-plan.json"
SUMMARY="databricks-summary.txt"

: "${DATABRICKS_HOST:?add the Jenkins credential gpnip-databricks-host}"
: "${DATABRICKS_TOKEN:?add the Jenkins credential gpnip-databricks-token}"

# Databricks no longer publishes a container for its CLI, only this download.
install_cli() {
    [ -x "$CLI" ] && return

    local archive="databricks_cli_${CLI_VERSION}_linux_amd64.tar.gz" folder
    local source="https://github.com/databricks/cli/releases/download/v${CLI_VERSION}"
    folder="$(mktemp -d)"

    curl -fsSL --retry 3 -o "$folder/$archive" "$source/$archive"
    curl -fsSL --retry 3 -o "$folder/sums" "$source/databricks_cli_${CLI_VERSION}_SHA256SUMS"
    # Stops here if the download is damaged or is not the published file.
    (cd "$folder" && grep " ${archive}\$" sums | sha256sum -c -)
    tar -xzf "$folder/$archive" -C "$folder"

    # Moved in one step, so a build that is cut off leaves no half program behind.
    mkdir -p "$(dirname "$CLI")"
    mv "$folder/databricks" "$CLI"
    rm -rf "$folder"
}

databricks() {
    (cd databricks && "$CLI" "$@")
}

# The server's own role cannot see Kafka; gpnip-terraform-platform can (ADR 0021).
kafka() {
    AWS_ACCESS_KEY_ID="$KEY_ID" AWS_SECRET_ACCESS_KEY="$KEY" AWS_SESSION_TOKEN="$SESSION" \
        aws kafka "$@" --output text
}

look_up_values() {
    local account credentials arn brokers
    account="$(aws sts get-caller-identity --query Account --output text)"
    credentials="$(aws sts assume-role --role-session-name gpnip-databricks \
        --role-arn "arn:aws:iam::${account}:role/gpnip-terraform-platform" \
        --query 'Credentials.[AccessKeyId,SecretAccessKey,SessionToken]' --output text)"
    read -r KEY_ID KEY SESSION <<<"$credentials"

    arn="$(kafka list-clusters-v2 --cluster-name-filter "$CLUSTER" \
        --query "ClusterInfoList[?ClusterName=='${CLUSTER}'].ClusterArn | [0]")"

    if [ "$arn" = None ]; then
        echo "error: there is no Kafka cluster $CLUSTER, so its addresses are unknown" >&2
        exit 1
    fi

    brokers="$(kafka get-bootstrap-brokers --cluster-arn "$arn" \
        --query BootstrapBrokerStringPublicSaslIam)"

    if [ "$brokers" = None ]; then
        echo "error: $CLUSTER has no public address. Run the job gpnip-platform with ACTION = public" >&2
        exit 1
    fi

    # AWS gives the addresses in any order. Sorted, they do not look like a change.
    BUNDLE_VAR_kafka_brokers="$(tr ',' '\n' <<<"$brokers" | sort | paste -sd, -)"
    BUNDLE_VAR_data_bucket="gpnip-data-${account}"
    export BUNDLE_VAR_kafka_brokers BUNDLE_VAR_data_bucket
}

plan() {
    rm -f "$PLAN" "$SUMMARY"
    databricks bundle validate --strict
    databricks bundle plan
    databricks bundle plan -o json >"$PLAN"
    # Stops here if the plan would create a second pipeline or delete anything.
    python3 ci/databricks_plan.py check "$PLAN" | tee "$SUMMARY"
}

# bind <name in the bundle> <list command> <names it may have in the workspace...>
bind() {
    local key="$1" kind="$2" name id=""
    shift 2

    for name in "$@"; do
        if [ "$kind" = pipeline ]; then
            id="$(databricks pipelines list-pipelines --filter "name LIKE '$name'" -o json |
                python3 ci/databricks_plan.py id pipeline "$name")"
        else
            id="$(databricks jobs list --name "$name" -o json |
                python3 ci/databricks_plan.py id job "$name")"
        fi
        [ -n "$id" ] && break
    done

    if [ -z "$id" ]; then
        echo "error: no $kind called $* in the workspace" >&2
        exit 1
    fi

    if grep -qx "$key $id" <<<"$BOUND"; then
        echo "$key: taken over already"
    else
        databricks bundle deployment bind "$key" "$id" --auto-approve
    fi
}

case "${1:-}" in
plan | bind | deploy) install_cli ;;
esac

case "${1:-}" in
plan)
    look_up_values
    plan
    ;;
bind)
    look_up_values
    BOUND="$(databricks bundle summary -o json | python3 ci/databricks_plan.py bound)"
    bind gpnip_live pipeline gpnip_live
    bind gpnip_lakehouse job gpnip_lakehouse
    bind gpnip_backfill job gpnip_backfill
    bind gpnip_live_stream job gpnip_live_stream gpnip_live
    ;;
deploy)
    look_up_values
    [ -f "$PLAN" ] || plan
    # Refused by Databricks if somebody deployed after the plan was made.
    databricks bundle deploy --plan "../$PLAN"
    rm -f "$PLAN"
    databricks bundle summary
    ;;
*)
    echo "usage: bash ci/databricks.sh plan|bind|deploy" >&2
    exit 2
    ;;
esac
