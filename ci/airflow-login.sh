#!/usr/bin/env bash
# Airflow's login for Databricks, kept encrypted in AWS Systems Manager Parameter Store.
#   bash ci/airflow-login.sh store    save the workspace address and the token
#   bash ci/airflow-login.sh remove   delete them, together with Airflow
#
# store needs DATABRICKS_HOST and DATABRICKS_TOKEN (Jenkins credentials). Only Airflow's
# role can read the value (terraform/airflow-role.tf).
set -euo pipefail

PARAMETER="/gpnip/airflow/databricks"

# The server's own role may not do this; gpnip-terraform-platform may (ADR 0021).
switch_role() {
    local account credentials
    account="$(aws sts get-caller-identity --query Account --output text)"
    credentials="$(aws sts assume-role --role-session-name gpnip-airflow-login \
        --role-arn "arn:aws:iam::${account}:role/gpnip-terraform-platform" \
        --query 'Credentials.[AccessKeyId,SecretAccessKey,SessionToken]' --output text)"
    read -r KEY_ID KEY SESSION <<<"$credentials"
}

ssm() {
    AWS_ACCESS_KEY_ID="$KEY_ID" AWS_SECRET_ACCESS_KEY="$KEY" AWS_SESSION_TOKEN="$SESSION" \
        aws ssm "$@"
}

case "${1:-}" in
store)
    : "${DATABRICKS_HOST:?add the Jenkins credential gpnip-databricks-host}"
    : "${DATABRICKS_TOKEN:?add the Jenkins credential gpnip-databricks-token}"
    switch_role

    # Through a private file, because every process on the server can see a command line.
    request="$(mktemp)"
    trap 'rm -f "$request"' EXIT
    PARAMETER="$PARAMETER" python3 -c '
import json, os
login = {"host": os.environ["DATABRICKS_HOST"].strip(), "token": os.environ["DATABRICKS_TOKEN"].strip()}
print(json.dumps({"Name": os.environ["PARAMETER"], "Type": "SecureString", "Overwrite": True,
                  "Value": json.dumps(login)}))' >"$request"
    ssm put-parameter --cli-input-json "file://$request" >/dev/null
    echo "Airflow can log in to Databricks."
    ;;
remove)
    switch_role

    if message="$(ssm delete-parameter --name "$PARAMETER" 2>&1)"; then
        echo "Airflow's login for Databricks is deleted."
    elif [[ "$message" == *ParameterNotFound* ]]; then
        echo "There is no login for Databricks to delete."
    else
        echo "$message" >&2
        exit 1
    fi
    ;;
*)
    echo "usage: bash ci/airflow-login.sh store|remove" >&2
    exit 2
    ;;
esac
