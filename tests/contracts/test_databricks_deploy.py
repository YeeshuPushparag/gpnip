"""Deploying the Databricks bundle: the script, the plan check and the two Jenkins jobs.

``ci/databricks.sh`` is run for real with stand-ins for the Databricks CLI, its download and aws.
"""
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = (ROOT / "ci" / "databricks.sh").read_text(encoding="utf-8")
JOB = (ROOT / "jenkins" / "databricks.Jenkinsfile").read_text(encoding="utf-8")
MAIN = (ROOT / "Jenkinsfile").read_text(encoding="utf-8")

sys.path.insert(0, str(ROOT / "ci"))
import databricks_plan  # noqa: E402

needs_bash = pytest.mark.skipif(
    shutil.which("bash") is None or sys.platform == "win32",
    reason="needs bash on Linux or macOS")

LIVE = "resources.pipelines.gpnip_live"


def stage(text, name):
    return text.split(f"stage('{name}')")[1].split("stage('")[0]


# ---- the check of the plan ----

@pytest.mark.parametrize("plan", [
    {},
    {LIVE: {"action": "skip"}},
    {LIVE: {"action": "update", "changes": {"catalog": {"action": "skip"}}}, "resources.jobs.a": {"action": "create"}},
])
def test_a_harmless_plan_is_allowed(plan):
    assert databricks_plan.problems(plan) == []


@pytest.mark.parametrize("plan", [
    {LIVE: {"action": "create"}},
    {LIVE: {"action": "recreate"}},
    {LIVE: {"action": "delete"}},
    {"resources.jobs.a": {"action": "delete"}},
    {LIVE: {"action": "update", "changes": {"catalog": {"action": "update"}}}},
    {LIVE: {"action": "update", "changes": {"schema": {"action": "update"}}}},
])
def test_a_plan_that_could_cost_data_is_refused(plan):
    assert len(databricks_plan.problems(plan)) == 1


def rows(*names):
    return [{"job_id": n, "settings": {"name": name}} for n, name in enumerate(names, 1)]


def test_two_jobs_with_one_name_are_not_guessed():
    with pytest.raises(SystemExit, match="2 jobs"):
        databricks_plan.job_id(rows("a", "a"), "a")


def test_only_the_exact_name_counts_and_the_new_one_first():
    assert databricks_plan.job_id(rows("new_copy", "old"), "new", "old") == "2"
    assert databricks_plan.job_id(rows("old", "new"), "new", "old") == "2"


def test_a_missing_job_shows_what_is_there():
    with pytest.raises(SystemExit, match="no job called a.*something else"):
        databricks_plan.job_id(rows("something else"), "a")


@pytest.mark.parametrize("ids", [[], ["p-1", "p-2"]])
def test_the_live_job_must_run_exactly_one_pipeline(ids):
    tasks = [{"pipeline_task": {"pipeline_id": i}} for i in ids]
    with pytest.raises(SystemExit, match="one pipeline"):
        databricks_plan.pipeline_id({"settings": {"tasks": tasks}})


def test_the_dashboards_get_a_warehouse():
    classic, serverless = {"id": "w-1", "name": "a"}, {"id": "w-2", "name": "b", "enable_serverless_compute": True}

    assert databricks_plan.warehouse_id([classic]) == "w-1"
    assert databricks_plan.warehouse_id([classic, serverless]) == "w-2"

    for nothing in ([], None):
        with pytest.raises(SystemExit, match="no SQL warehouse"):
            databricks_plan.warehouse_id(nothing)


# ---- the script ----

CLI = r'''
echo "cli $*" >> "$STUB_LOG"
echo "live ${BUNDLE_VAR_live_status-unset}" >> "$STUB_LOG"
echo "schedules ${BUNDLE_VAR_schedules_status-unset}" >> "$STUB_LOG"
echo "brokers $BUNDLE_VAR_kafka_brokers bucket $BUNDLE_VAR_data_bucket" >> "$STUB_LOG"
case "$*" in
  "jobs get 7 -o json") echo '{"settings": {"tasks": [{"pipeline_task": {"pipeline_id": "p-1"}}]}}' ;;
  "jobs list -o json") echo "$STUB_JOBS" ;;
  "apps get gpnip-analyst -o json") [ -n "$STUB_APP" ] && printf '{"compute_status": {"state": "%s"}}' "$STUB_APP" || exit 1 ;;
  "api get /api/2.2/jobs/get?job_id=7") echo "$STUB_LIVE" ;;
  "api get /api/2.2/jobs/get?job_id=8") echo "$STUB_NIGHT" ;;
  "api get /api/2.2/jobs/get?job_id=9") echo "$STUB_NIGHT" | sed 's/8/9/' ;;
  "alerts-v2 list-alerts -o json") echo "$STUB_ALERTS" ;;
  "warehouses list -o json") echo '[{"id": "w-1", "name": "Starter"}]' ;;
  *"summary -o json"*) echo "$STUB_SUMMARY" ;;
  *"plan -o json"*) printf '{"plan": {"resources.pipelines.gpnip_live": {"action": "%s"}}}' "$STUB_ACTION" ;;
esac
'''


def jobs(*names):
    ids = {"gpnip_lakehouse": 8, "gpnip_train_fraud_model": 9}
    return json.dumps([{"job_id": ids.get(name, 7), "settings": {"name": name}} for name in names])


def live(status):
    """The live job as the API answers, with settings that must not get lost."""
    return json.dumps({"job_id": 7, "settings": {
        "name": "gpnip_live_stream", "continuous": {"pause_status": status},
        "performance_target": "PERFORMANCE_OPTIMIZED", "tasks": [{"task_key": "live"}]}})


def night(status):
    return json.dumps({"job_id": 8, "settings": {
        "name": "a job", "schedule": {"quartz_cron_expression": "0 0 2 * * ?", "pause_status": status}, "tasks": []}})


def alert(status, **more):
    return {"id": "a-1", "display_name": "gpnip_check_warnings", "query_text": "SELECT\n  1", "warehouse_id": "w-1",
            "evaluation": {"source": {"name": "problems"}}, "lifecycle_state": "ACTIVE",
            "schedule": {"quartz_cron_schedule": "0 0 9 * * ?", "pause_status": status}, **more}


AWS = r'''
case "$*" in
  *get-caller-identity*) echo 123456789012 ;;
  *assume-role*) printf 'ID\tKEY\tSESSION\n' ;;
  *list-clusters-v2*) [ "$AWS_SESSION_TOKEN" = SESSION ] && echo "${STUB_ARN:-arn:cluster}" ;;
  *get-bootstrap-brokers*) echo "${STUB_BROKERS:-b-2.x:9198,b-1.x:9198}" ;;
esac
'''


CURL = r'''
echo "curl ${*: -1}" >> "$STUB_LOG"
while [ "$1" != -o ]; do shift; done
cp "$STUB_DOWNLOADS/$(basename "$3")" "$2"
'''

ARCHIVE = "databricks_cli_1.33.0_linux_amd64.tar.gz"
SUMS = "databricks_cli_1.33.0_SHA256SUMS"


@pytest.fixture
def job(tmp_path):
    project, tools, log = tmp_path / "project", tmp_path / "bin", tmp_path / "log"
    (project / "ci").mkdir(parents=True)
    (project / "databricks").mkdir()
    tools.mkdir()

    for name in ("databricks.sh", "databricks_plan.py"):
        shutil.copy(ROOT / "ci" / name, project / "ci")

    for name, body in (("curl", CURL), ("aws", AWS)):
        (tools / name).write_text("#!/bin/bash\n" + body, encoding="utf-8")
        (tools / name).chmod(0o755)

    downloads = tmp_path / "downloads"
    downloads.mkdir()
    program = ("#!/bin/bash\n" + CLI).encode()

    with tarfile.open(downloads / ARCHIVE, "w:gz") as archive:
        entry = tarfile.TarInfo("databricks")
        entry.size, entry.mode = len(program), 0o755
        archive.addfile(entry, io.BytesIO(program))

    digest = hashlib.sha256((downloads / ARCHIVE).read_bytes()).hexdigest()
    (downloads / SUMS).write_text(f"{'0' * 64}  another.zip\n{digest}  {ARCHIVE}\n")

    # The tests' own Python, because the slim container has no other.
    (tools / "python3").symlink_to(sys.executable)

    def run(action, **env):
        log.write_text("")
        result = subprocess.run(
            ["bash", "ci/databricks.sh", action], cwd=project, text=True, capture_output=True,
            env={"PATH": f"{tools}:/usr/bin:/bin", "STUB_LOG": str(log),
                 "HOME": str(tmp_path / "home"), "STUB_DOWNLOADS": str(downloads),
                 "DATABRICKS_HOST": "https://workspace", "DATABRICKS_TOKEN": "secret-token",
                 "STUB_ACTION": "update", "STUB_SUMMARY": "{}", "STUB_LIVE": live("PAUSED"), "STUB_NIGHT": night("UNPAUSED"), "STUB_ALERTS": json.dumps([alert("UNPAUSED")]), "STUB_JOBS": jobs("gpnip_lakehouse", "gpnip_backfill", "gpnip_live"), **env})
        calls = re.findall(r"^cli (.+)", log.read_text(), re.M)
        return result, calls

    run.project, run.log, run.downloads = project, log, downloads
    run.home = tmp_path / "home"
    return run


@needs_bash
def test_plan_changes_nothing(job):
    result, calls = job("plan")

    assert result.returncode == 0, result.stderr
    assert not [c for c in calls if "deploy" in c]
    assert (job.project / "databricks-summary.txt").read_text() == "1 to update\n"


@needs_bash
def test_the_values_come_from_aws(job):
    job("plan")
    assert "brokers b-1.x:9198,b-2.x:9198 bucket gpnip-data-123456789012" in job.log.read_text()


@needs_bash
@pytest.mark.parametrize("env, message", [
    ({"STUB_ARN": "None"}, "no Kafka cluster"),
    ({"STUB_BROKERS": "None"}, "no public address"),
])
def test_without_a_kafka_address_nothing_is_deployed(job, env, message):
    result, calls = job("deploy", **env)
    assert result.returncode != 0 and message in result.stderr and calls == []


@needs_bash
def test_deploy_runs_exactly_the_saved_plan(job):
    job("plan")
    result, calls = job("deploy")

    assert result.returncode == 0, result.stderr
    bundle = [c for c in calls if c.startswith("bundle ")]
    assert bundle[0] == "bundle deploy --plan ../databricks-plan.json"
    assert not (job.project / "databricks-plan.json").exists()


@needs_bash
def test_deploy_without_a_plan_makes_and_checks_one(job):
    result, calls = job("deploy")

    assert result.returncode == 0, result.stderr
    assert calls.index("bundle plan -o json") < calls.index("bundle deploy --plan ../databricks-plan.json")


@needs_bash
@pytest.mark.parametrize("action", ["create", "recreate", "delete"])
def test_a_dangerous_plan_is_never_deployed(job, action):
    result, calls = job("deploy", STUB_ACTION=action)
    assert result.returncode != 0
    assert not [c for c in calls if c.startswith("bundle deploy ")]


@needs_bash
def test_a_refused_plan_is_not_used_by_a_later_deploy(job):
    assert job("plan", STUB_ACTION="recreate")[0].returncode != 0
    result, calls = job("deploy", STUB_ACTION="recreate")
    assert result.returncode != 0
    assert not [c for c in calls if c.startswith("bundle deploy ")]


@needs_bash
def test_bind_takes_over_everything_also_under_its_old_name(job):
    result, calls = job("bind")

    assert result.returncode == 0, result.stderr
    assert [c for c in calls if "deployment bind" in c] == [
        "bundle deployment bind gpnip_live p-1 --auto-approve",
        "bundle deployment bind gpnip_lakehouse 8 --auto-approve",
        "bundle deployment bind gpnip_backfill 7 --auto-approve",
        "bundle deployment bind gpnip_live_stream 7 --auto-approve",
    ]


@needs_bash
def test_bind_can_be_repeated(job):
    done = {"pipelines": {"gpnip_live": {"id": "p-1"}},
            "jobs": {name: {"id": "8" if name == "gpnip_lakehouse" else "7"} for name in ("gpnip_lakehouse", "gpnip_backfill", "gpnip_live_stream")}}
    result, calls = job("bind", STUB_SUMMARY=json.dumps({"resources": done}))

    assert result.returncode == 0, result.stderr
    assert not [c for c in calls if "deployment bind" in c]


@needs_bash
def test_bind_stops_when_something_is_missing(job):
    result, calls = job("bind", STUB_JOBS=jobs("gpnip_lakehouse"))
    assert result.returncode != 0 and "no job called gpnip_backfill" in result.stderr
    assert not [c for c in calls if "deployment bind" in c]


@needs_bash
def test_the_token_is_never_on_a_command_line_or_in_the_log(job):
    result, _ = job("deploy")
    assert "secret-token" not in job.log.read_text() + result.stdout + result.stderr


@needs_bash
def test_without_a_login_it_says_what_to_add(job):
    result, _ = job("plan", DATABRICKS_TOKEN="")
    assert result.returncode != 0 and "gpnip-databricks-token" in result.stderr


@needs_bash
def test_the_command_line_is_downloaded_only_once(job):
    job("plan")
    assert job.log.read_text().count("curl https://github.com/databricks/cli/releases/") == 2
    job("plan")
    assert "curl" not in job.log.read_text()


@needs_bash
@pytest.mark.parametrize("sums", ["", f"{'0' * 64}  {ARCHIVE}\n"])
def test_a_download_that_is_not_the_published_one_is_never_run(job, sums):
    (job.downloads / SUMS).write_text(sums)
    result, calls = job("deploy")
    assert result.returncode != 0 and calls == []
    assert not list(job.home.rglob("databricks"))


def test_the_command_line_has_a_fixed_version():
    assert re.search(r'CLI_VERSION="\d+\.\d+\.\d+"', SCRIPT)


# ---- the two jobs ----

def test_a_push_deploys_only_from_main_and_only_after_the_tests():
    deploy = stage(MAIN, "Deploy to Databricks")
    assert "branch 'main'" in deploy and "changeset 'databricks/**'" in deploy
    assert MAIN.index("stage('Test')") < MAIN.index("stage('Deploy to Databricks')")


def test_the_login_is_given_to_the_deployment_only():
    assert "credentials(" not in MAIN.split("stage('Deploy to Databricks')")[0]


@needs_bash
@pytest.mark.parametrize("action, before, after", [
    ("live-on", "PAUSED", "UNPAUSED"), ("live-off", "UNPAUSED", "PAUSED"), ("live-on", "UNPAUSED", "UNPAUSED"),
])
def test_the_live_switch_changes_only_the_switch(job, action, before, after):
    result, calls = job(action, STUB_JOBS=jobs("gpnip_live_stream"), STUB_LIVE=live(before))
    (sent,) = [c.split(" --json ")[1] for c in calls if c.startswith("api post /api/2.2/jobs/reset")]

    assert result.returncode == 0, result.stderr
    assert json.loads(sent) == {"job_id": 7, "new_settings": json.loads(live(after))["settings"]}
    assert not [c for c in calls if c.startswith("bundle")], "nothing is deployed"

    ended = [json.loads(c.split(" --json ")[1]) for c in calls if "/runs/cancel-all" in c]
    assert ended == ([{"job_id": 7}] if after == "PAUSED" else []), "off ends the present run too"


@needs_bash
@pytest.mark.parametrize("names, now, expected", [
    (["gpnip_live_stream"], "UNPAUSED", "UNPAUSED"), (["gpnip_live_stream"], "PAUSED", "PAUSED"),
    (["something else"], "UNPAUSED", "PAUSED"),
])
def test_a_deployment_keeps_the_live_stream_as_it_is(job, names, now, expected):
    result, _ = job("deploy", STUB_JOBS=jobs(*names), STUB_LIVE=live(now))

    assert result.returncode == 0, result.stderr
    assert re.findall(r"^live (\w+)\ncli|^cli bundle deploy.*\nlive (\w+)", job.log.read_text(), re.M)[-1][1] == expected


@needs_bash
def test_the_app_gets_its_rights_before_it_starts(job):
    result, calls = job("app-on")
    assert result.returncode == 0, result.stderr
    assert [c for c in calls if c.startswith(("bundle", "apps"))] == [
        "bundle run gpnip_app_rights", "bundle run gpnip_analyst"]

    result, calls = job("app-off")
    assert result.returncode == 0 and calls == ["apps stop gpnip-analyst"]


@needs_bash
@pytest.mark.parametrize("state, started", [("ACTIVE", True), ("STOPPED", False), ("", False)])
def test_a_deployment_starts_only_a_running_app_again(job, state, started):
    result, calls = job("deploy", STUB_APP=state)
    assert result.returncode == 0, result.stderr
    runs = [c for c in calls if c.startswith("bundle run")]
    assert runs == (["bundle run gpnip_app_rights", "bundle run gpnip_analyst"] if started else [])
    assert calls.index("apps get gpnip-analyst -o json") < next(n for n, c in enumerate(calls) if c.startswith("bundle deploy"))


@needs_bash
@pytest.mark.parametrize("action, before, after", [
    ("schedules-off", "UNPAUSED", "PAUSED"), ("schedules-on", "PAUSED", "UNPAUSED")])
def test_the_schedules_have_a_button(job, action, before, after):
    result, calls = job(action, STUB_JOBS=jobs("gpnip_lakehouse", "gpnip_train_fraud_model"), STUB_NIGHT=night(before))
    assert result.returncode == 0, result.stderr
    sent = [json.loads(c.split(" --json ")[1]) for c in calls if c.startswith("api post /api/2.2/jobs/reset")]
    assert [s["job_id"] for s in sent] == [8, 9]
    assert all(s["new_settings"] == json.loads(night(after))["settings"] for s in sent), "only the switch changes"
    assert not [c for c in calls if c.startswith("bundle") or "cancel" in c], "a running job may finish"

    patch, = [c for c in calls if c.startswith("api patch")]
    address, body = patch.split(" --json ")
    assert address == "api patch /api/2.0/alerts/a-1?update_mask=schedule.pause_status"
    assert json.loads(body)["schedule"] == {"quartz_cron_schedule": "0 0 9 * * ?", "pause_status": after}


@pytest.mark.parametrize("alerts", [None, [], [alert("PAUSED"), alert("PAUSED", id="a-2")], [alert("PAUSED", lifecycle_state="DELETED")]])
def test_the_alert_is_not_guessed(alerts):
    with pytest.raises(SystemExit, match="there should be one"):
        databricks_plan.alert_update(alerts, "gpnip_check_warnings", "PAUSED")


def test_a_deleted_alert_does_not_count():
    old = alert("UNPAUSED", id="a-0", lifecycle_state="DELETED")
    assert databricks_plan.alert_update([old, alert("UNPAUSED")], "gpnip_check_warnings", "PAUSED")[0] == "a-1"


@needs_bash
@pytest.mark.parametrize("now", ["PAUSED", "UNPAUSED"])
def test_a_deployment_keeps_the_schedules_as_they_are(job, now):
    result, _ = job("deploy", STUB_NIGHT=night(now))
    assert result.returncode == 0, result.stderr
    assert re.findall(r"^cli bundle deploy.*\nlive \w+\nschedules (\w+)", job.log.read_text(), re.M) == [now]


def test_the_manual_job_never_starts_by_itself_and_plans_first():
    assert not re.search(r"triggers|cron|pollSCM|githubPush", JOB)
    choices = re.search(r"choices: \[([^\]]+)\]", JOB).group(1)
    assert re.findall(r"'(\w+)'", choices) == ["plan", "bind", "deploy"]


def test_the_manual_job_asks_before_it_deploys():
    assert JOB.index("stage('Plan')") < JOB.index("stage('Approve')") < JOB.index("stage('Deploy')")
    assert "input message" in stage(JOB, "Approve")
    assert JOB.count("ci/databricks.sh deploy") == 1
    assert all("params.ACTION == 'deploy'" in stage(JOB, n) for n in ("Approve", "Deploy"))
