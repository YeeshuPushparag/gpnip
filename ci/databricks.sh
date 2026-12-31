#!/usr/bin/env bash
# Deploys the bundle in databricks/ to the Databricks workspace.
#   bash ci/databricks.sh plan     show what a deployment would change; change nothing
#   bash ci/databricks.sh bind     once: take over the pipeline and jobs that exist already
#   bash ci/databricks.sh deploy   deploy the saved plan, or make one first
#   bash ci/databricks.sh live-on  switch the live stream on; live-off switches it off
#   bash ci/databricks.sh schedules-on   the nightly job, the monthly training and the alert run by themselves;
#                                        schedules-off: only by hand
#   bash ci/databricks.sh app-on   start the analyst's app with the deployed code; app-off stops it
#
# Needs DATABRICKS_HOST and DATABRICKS_TOKEN (Jenkins credentials). Everything else is
# looked up: the bucket from the AWS account, the Kafka addresses from the running cluster,
# the SQL warehouse of the dashboards and the state of the live stream from the workspace.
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
    local account credentials arn brokers jobs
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

    BUNDLE_VAR_warehouse_id="$(databricks warehouses list -o json | python3 ci/databricks_plan.py warehouse)"
    export BUNDLE_VAR_warehouse_id

    # A deployment leaves the live stream and the schedules as they are: on stays on, off stays off.
    BUNDLE_VAR_live_status=PAUSED
    BUNDLE_VAR_schedules_status=PAUSED
    jobs="$(databricks jobs list -o json)"

    # Without the job there is nothing to keep: this is the first deployment.
    if grep -q '"gpnip_live_stream"' <<<"$jobs"; then
        BUNDLE_VAR_live_status="$(job_settings gpnip_live_stream "$jobs" | python3 ci/databricks_plan.py status)"
    fi
    if grep -q '"gpnip_lakehouse"' <<<"$jobs"; then
        BUNDLE_VAR_schedules_status="$(job_settings gpnip_lakehouse "$jobs" | python3 ci/databricks_plan.py status)"
    fi

    export BUNDLE_VAR_live_status BUNDLE_VAR_schedules_status
}

# job_settings <name> <list of all jobs>: the complete settings of this job.
job_settings() {
    local id
    id="$(python3 ci/databricks_plan.py job "$1" <<<"$2")"
    databricks api get "/api/2.2/jobs/get?job_id=$id"
}

# switch <job> PAUSED or UNPAUSED. The button in the workspace cannot do this for a job of the
# bundle, because it changes only one setting; here the complete settings are sent back.
switch() {
    local settings
    settings="$(job_settings "$1" "$(databricks jobs list -o json)" | python3 ci/databricks_plan.py settings "$2")"
    databricks api post /api/2.2/jobs/reset --json "$settings" >/dev/null

    if [ "$1 $2" = "gpnip_live_stream PAUSED" ]; then  # off means now, not after the run that has begun
        databricks api post /api/2.2/jobs/runs/cancel-all \
            --json "$(python3 -c 'import json, sys; print(json.dumps({"job_id": json.load(sys.stdin)["job_id"]}))' <<<"$settings")" >/dev/null
    fi

    echo "$1 is now $2"
}

# switch_alert PAUSED or UNPAUSED
switch_alert() {
    local id body found
    found="$(databricks alerts-v2 list-alerts -o json | python3 ci/databricks_plan.py alert gpnip_check_warnings "$1")"
    read -r id body <<<"$found"
    databricks api patch "/api/2.0/alerts/$id?update_mask=schedule.pause_status" --json "$body" >/dev/null
    echo "The alert gpnip_check_warnings is now $1"
}

# Both wait for the end. Without its rights the app would show only errors.
start_app() {
    databricks bundle run gpnip_app_rights
    databricks bundle run gpnip_analyst
}

plan() {
    rm -f "$PLAN" "$SUMMARY"
    databricks bundle validate --strict
    databricks bundle plan
    databricks bundle plan -o json >"$PLAN.unchecked"
    # Stops here if the plan could cost data. Only a checked plan gets the name that
    # deploy looks for.
    python3 ci/databricks_plan.py check "$PLAN.unchecked" | tee "$SUMMARY"
    mv "$PLAN.unchecked" "$PLAN"
}

# bind <name in the bundle> <id in the workspace>
bind() {
    local key="$1" id="$2"

    if grep -qx "$key $id" <<<"$BOUND"; then
        echo "$key: taken over already"
    else
        databricks bundle deployment bind "$key" "$id" --auto-approve
    fi
}

case "${1:-}" in
plan | bind | deploy | live-on | live-off | schedules-on | schedules-off | app-on | app-off) install_cli ;;
esac

case "${1:-}" in
plan)
    look_up_values
    plan
    ;;
bind)
    look_up_values
    BOUND="$(databricks bundle summary -o json | python3 ci/databricks_plan.py bound)"
    # Every id is looked up before the first one is taken over.
    JOBS="$(databricks jobs list -o json)"
    LAKEHOUSE="$(python3 ci/databricks_plan.py job gpnip_lakehouse <<<"$JOBS")"
    BACKFILL="$(python3 ci/databricks_plan.py job gpnip_backfill <<<"$JOBS")"
    LIVE="$(python3 ci/databricks_plan.py job gpnip_live_stream gpnip_live <<<"$JOBS")"
    # The right pipeline is the one that the live job runs.
    PIPELINE="$(databricks jobs get "$LIVE" -o json | python3 ci/databricks_plan.py pipeline)"

    bind gpnip_live "$PIPELINE"
    bind gpnip_lakehouse "$LAKEHOUSE"
    bind gpnip_backfill "$BACKFILL"
    bind gpnip_live_stream "$LIVE"
    ;;
deploy)
    look_up_values
    [ -f "$PLAN" ] || plan
    # Before the first deployment there is no app, which counts as off.
    APP="$({ databricks apps get gpnip-analyst -o json 2>/dev/null || echo '{}'; } | python3 ci/databricks_plan.py app-status)"
    # Refused by Databricks if somebody deployed after the plan was made.
    databricks bundle deploy --plan "../$PLAN"
    rm -f "$PLAN"
    databricks bundle summary

    # A running app keeps its old code until it is started again. One that is off stays off.
    if [ "$APP" = on ]; then
        start_app
    fi
    ;;
live-on)
    switch gpnip_live_stream UNPAUSED
    ;;
live-off)
    switch gpnip_live_stream PAUSED
    ;;
schedules-on)
    switch gpnip_lakehouse UNPAUSED
    switch gpnip_train_fraud_model UNPAUSED
    switch_alert UNPAUSED
    ;;
schedules-off)  # a run that has begun may finish
    switch gpnip_lakehouse PAUSED
    switch gpnip_train_fraud_model PAUSED
    switch_alert PAUSED
    ;;
app-on)
    look_up_values
    start_app
    ;;
app-off)
    databricks apps stop gpnip-analyst
    ;;
*)
    echo "usage: bash ci/databricks.sh plan|bind|deploy|live-on|live-off|schedules-on|schedules-off|app-on|app-off" >&2
    exit 2
    ;;
esac
