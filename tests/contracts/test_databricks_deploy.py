"""Deploying the Databricks bundle: the script, the plan check and the two Jenkins jobs.

``ci/databricks.sh`` is run for real with stand-ins for docker (the Databricks CLI) and aws.
"""
import json
import re
import shutil
import subprocess
import sys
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
    {LIVE: {"action": "update"}, "resources.jobs.a": {"action": "create"}},
])
def test_a_harmless_plan_is_allowed(plan):
    assert databricks_plan.problems(plan) == []


@pytest.mark.parametrize("plan", [
    {LIVE: {"action": "create"}},
    {LIVE: {"action": "recreate"}},
    {LIVE: {"action": "delete"}},
    {"resources.jobs.a": {"action": "delete"}},
])
def test_a_plan_that_could_cost_data_is_refused(plan):
    assert len(databricks_plan.problems(plan)) == 1


def test_two_jobs_with_one_name_are_not_guessed():
    rows = [{"job_id": n, "settings": {"name": "a"}} for n in (1, 2)]
    with pytest.raises(SystemExit):
        databricks_plan.only_id(rows, "job", "a")


def test_only_the_exact_name_counts():
    rows = [{"pipeline_id": "1", "name": "gpnip_live_old"}, {"pipeline_id": "2", "name": "gpnip_live"}]
    assert databricks_plan.only_id(rows, "pipeline", "gpnip_live") == "2"
    assert databricks_plan.only_id(None, "pipeline", "gpnip_live") == ""


# ---- the script ----

DOCKER = r'''
echo "docker $*" >> "$STUB_LOG"
echo "brokers $BUNDLE_VAR_kafka_brokers bucket $BUNDLE_VAR_data_bucket" >> "$STUB_LOG"
for last in "$@"; do [ "$before" = --name ] && name="$last"; before="$last"; done
case "$*" in
  *"list-pipelines"*) echo '[{"pipeline_id": "p-1", "name": "gpnip_live"}]' ;;
  *"jobs list"*)
     if [ "$name" = "$STUB_MISSING" ] || [ "$name" = gpnip_live_stream ]; then echo '[]'
     else printf '[{"job_id": 7, "settings": {"name": "%s"}}]' "$name"; fi ;;
  *"summary -o json"*) echo "$STUB_SUMMARY" ;;
  *"plan -o json"*) printf '{"plan": {"resources.pipelines.gpnip_live": {"action": "%s"}}}' "$STUB_ACTION" ;;
esac
'''

AWS = r'''
case "$*" in
  *get-caller-identity*) echo 123456789012 ;;
  *assume-role*) printf 'ID\tKEY\tSESSION\n' ;;
  *list-clusters-v2*) [ "$AWS_SESSION_TOKEN" = SESSION ] && echo "${STUB_ARN:-arn:cluster}" ;;
  *get-bootstrap-brokers*) echo "${STUB_BROKERS:-b-2.x:9198,b-1.x:9198}" ;;
esac
'''


@pytest.fixture
def job(tmp_path):
    project, tools, log = tmp_path / "project", tmp_path / "bin", tmp_path / "log"
    (project / "ci").mkdir(parents=True)
    (project / "databricks").mkdir()
    tools.mkdir()

    for name in ("databricks.sh", "databricks_plan.py"):
        shutil.copy(ROOT / "ci" / name, project / "ci")

    for name, body in (("docker", DOCKER), ("aws", AWS)):
        (tools / name).write_text("#!/bin/bash\n" + body, encoding="utf-8")
        (tools / name).chmod(0o755)

    # The tests' own Python, because the slim container has no other.
    (tools / "python3").symlink_to(sys.executable)

    def run(action, **env):
        log.write_text("")
        result = subprocess.run(
            ["bash", "ci/databricks.sh", action], cwd=project, text=True, capture_output=True,
            env={"PATH": f"{tools}:/usr/bin:/bin", "STUB_LOG": str(log),
                 "DATABRICKS_HOST": "https://workspace", "DATABRICKS_TOKEN": "secret-token",
                 "STUB_ACTION": "update", "STUB_SUMMARY": "{}", "STUB_MISSING": "", **env})
        calls = re.findall(r"ghcr\.io/databricks/cli:\S+ (.+)", log.read_text())
        return result, calls

    run.project, run.log = project, log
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
    assert calls[0] == "bundle deploy --plan ../databricks-plan.json"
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
def test_bind_takes_over_everything_also_under_its_old_name(job):
    result, calls = job("bind")

    assert result.returncode == 0, result.stderr
    assert [c for c in calls if "deployment bind" in c] == [
        "bundle deployment bind gpnip_live p-1 --auto-approve",
        "bundle deployment bind gpnip_lakehouse 7 --auto-approve",
        "bundle deployment bind gpnip_backfill 7 --auto-approve",
        "bundle deployment bind gpnip_live_stream 7 --auto-approve",
    ]


@needs_bash
def test_bind_can_be_repeated(job):
    done = {"pipelines": {"gpnip_live": {"id": "p-1"}},
            "jobs": {name: {"id": "7"} for name in ("gpnip_lakehouse", "gpnip_backfill", "gpnip_live_stream")}}
    result, calls = job("bind", STUB_SUMMARY=json.dumps({"resources": done}))

    assert result.returncode == 0, result.stderr
    assert not [c for c in calls if "deployment bind" in c]


@needs_bash
def test_bind_stops_when_something_is_missing(job):
    result, _ = job("bind", STUB_MISSING="gpnip_backfill")
    assert result.returncode != 0 and "no job called gpnip_backfill" in result.stderr


@needs_bash
def test_the_token_is_never_on_a_command_line_or_in_the_log(job):
    result, _ = job("deploy")
    assert "secret-token" not in job.log.read_text() + result.stdout + result.stderr


@needs_bash
def test_without_a_login_it_says_what_to_add(job):
    result, _ = job("plan", DATABRICKS_TOKEN="")
    assert result.returncode != 0 and "gpnip-databricks-token" in result.stderr


def test_the_command_line_has_a_fixed_version():
    assert re.search(r'DATABRICKS_IMAGE="ghcr\.io/databricks/cli:v\d+\.\d+\.\d+"', SCRIPT)


# ---- the two jobs ----

def test_a_push_deploys_only_from_main_and_only_after_the_tests():
    deploy = stage(MAIN, "Deploy to Databricks")
    assert "branch 'main'" in deploy and "changeset 'databricks/**'" in deploy
    assert MAIN.index("stage('Test')") < MAIN.index("stage('Deploy to Databricks')")


def test_the_login_is_given_to_the_deployment_only():
    assert "credentials(" not in MAIN.split("stage('Deploy to Databricks')")[0]


def test_the_manual_job_never_starts_by_itself_and_plans_first():
    assert not re.search(r"triggers|cron|pollSCM|githubPush", JOB)
    choices = re.search(r"choices: \[([^\]]+)\]", JOB).group(1)
    assert re.findall(r"'(\w+)'", choices) == ["plan", "bind", "deploy"]


def test_the_manual_job_asks_before_it_deploys():
    assert JOB.index("stage('Plan')") < JOB.index("stage('Approve')") < JOB.index("stage('Deploy')")
    assert "input message" in stage(JOB, "Approve")
    assert JOB.count("ci/databricks.sh deploy") == 1
    assert all("params.ACTION == 'deploy'" in stage(JOB, n) for n in ("Approve", "Deploy"))
