"""The manual Jenkins job for Kafka: what it runs, when it asks, when it refuses.

``ci/platform.sh`` is run for real with stand-ins for docker, aws and git, so a
mistake here is found before it can create or delete a cluster.
"""
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
JOB = (ROOT / "jenkins" / "platform.Jenkinsfile").read_text(encoding="utf-8")
SCRIPT = (ROOT / "ci" / "platform.sh").read_text(encoding="utf-8")

needs_bash = pytest.mark.skipif(
    shutil.which("bash") is None or sys.platform == "win32",
    reason="needs bash on Linux or macOS")


def stage(name: str) -> str:
    return JOB.split(f"stage('{name}')")[1].split("stage('")[0]


# ---- the job file ----

def test_the_job_never_starts_by_itself():
    assert not re.search(r"triggers|cron|pollSCM|githubPush", JOB)


def test_the_default_action_changes_nothing():
    choices = re.search(r"choices: \[([^\]]+)\]", JOB).group(1)

    assert re.findall(r"'(\w+)'", choices) == ["plan", "apply", "public", "destroy"]


def test_nothing_runs_before_the_approval():
    assert JOB.index("stage('Plan')") < JOB.index("stage('Approve')") < JOB.index("stage('Run')")
    assert JOB.count("ci/platform.sh run") == 1 and "ci/platform.sh run" in stage("Run")
    assert "input message" in stage("Approve")
    assert "timeout(time: 15" in stage("Approve")


def test_approval_and_run_happen_under_the_same_condition():
    conditions = [re.search(r"expression \{(.+)\}", stage(name)).group(1) for name in ("Approve", "Run")]

    assert conditions[0] == conditions[1]
    assert "params.ACTION != 'plan'" in conditions[0] and "tfplan" in conditions[0]


def test_only_one_run_at_a_time():
    assert "disableConcurrentBuilds()" in JOB


def test_an_unsaved_state_file_is_kept_before_the_workspace_is_deleted():
    assert "errored.tfstate" in JOB.split("unsuccessful {")[1].split("cleanup {")[0]
    assert "cleanWs()" in JOB.split("cleanup {")[1]


def test_the_terraform_version_is_pinned():
    assert re.search(r'TERRAFORM_IMAGE="hashicorp/terraform:\d+\.\d+\.\d+"', SCRIPT)


# ---- the script ----

STUBS = {
    "docker": (
        'echo "docker $*" >> "$STUB_LOG"\n'
        'case "$*" in\n'
        '  *" init "*) exit "${STUB_INIT:-0}" ;;\n'
        '  *" plan "*)\n'
        '    touch terraform/platform/tfplan\n'
        '    [ "${STUB_PLAN:-2}" = 2 ] && echo "Plan: 9 to add, 0 to change, 0 to destroy."\n'
        '    exit "${STUB_PLAN:-2}" ;;\n'
        '  *" apply "*) exit "${STUB_APPLY:-0}" ;;\n'
        '  *" state list") printf "%s" "${STUB_STATE-aws_msk_cluster.this}" ;;\n'
        'esac\n'
    ),
    "git": 'case "$2" in HEAD) echo "${STUB_HEAD:-aaa}" ;; *) echo aaa ;; esac\n',
    "aws": "echo 123456789012\n",
}


@pytest.fixture
def job(tmp_path):
    """A small copy of the project with stand-in tools. Returns (result, terraform calls)."""
    stack = tmp_path / "project" / "terraform" / "platform"
    stack.mkdir(parents=True)
    (tmp_path / "project" / "ci").mkdir()
    shutil.copy(ROOT / "ci" / "platform.sh", tmp_path / "project" / "ci")
    shutil.copy(ROOT / "terraform" / "platform" / "backend.hcl.example", stack)
    tools = tmp_path / "bin"
    tools.mkdir()

    for name, body in STUBS.items():
        (tools / name).write_text("#!/bin/bash\n" + body, encoding="utf-8")
        (tools / name).chmod(0o755)

    log = tmp_path / "log"

    def run(*args, **env):
        log.write_text("")
        result = subprocess.run(
            ["bash", "ci/platform.sh", *args], cwd=tmp_path / "project", text=True,
            capture_output=True,
            env={"PATH": f"{tools}:/usr/bin:/bin", "STUB_LOG": str(log), **env})
        calls = [re.split(r"hashicorp/terraform:\S+ ", line)[1] for line in log.read_text().splitlines()]

        return result, calls

    run.stack = stack
    run.log = log
    return run


@needs_bash
def test_plan_shows_and_saves_the_plan_without_applying(job):
    result, calls = job("plan", "plan")

    assert result.returncode == 0, result.stderr
    assert [c.split()[0] for c in calls] == ["init", "validate", "plan"]
    assert "-destroy" not in calls[2] and "-out=tfplan" in calls[2]
    assert (job.stack / "summary.txt").read_text() == "Plan: 9 to add, 0 to change, 0 to destroy.\n"


@needs_bash
def test_apply_and_plan_make_the_same_plan_and_destroy_a_destroying_one(job):
    assert job("plan", "apply")[1] == job("plan", "plan")[1]
    assert "-destroy" in job("plan", "destroy")[1][2]


@needs_bash
def test_public_asks_for_public_access_and_nothing_else_does(job):
    result, calls = job("plan", "public")

    assert result.returncode == 0, result.stderr
    assert calls[-1].startswith("plan ") and "-var public_access=true" in calls[-1]

    for action in ("plan", "apply", "destroy"):
        assert not any("public_access" in call for call in job("plan", action)[1])


@needs_bash
def test_public_needs_a_cluster_that_exists(job):
    result, calls = job("plan", "public", STUB_STATE="aws_security_group.kafka")

    assert result.returncode == 1
    assert "ACTION = apply first" in result.stderr
    assert not any(call.startswith("plan ") for call in calls)


@needs_bash
def test_nothing_to_change_leaves_no_plan_so_the_job_does_not_ask(job):
    result, _ = job("plan", "apply", STUB_PLAN="0")

    assert result.returncode == 0 and "Nothing to change" in result.stdout
    assert not (job.stack / "tfplan").exists()


@needs_bash
@pytest.mark.parametrize("failure", [{"STUB_PLAN": "1"}, {"STUB_INIT": "1"}])
def test_a_failed_plan_fails_the_job_and_leaves_no_plan(job, failure):
    result, _ = job("plan", "apply", **failure)

    assert result.returncode == 1
    assert not (job.stack / "tfplan").exists()


@needs_bash
def test_a_plan_left_from_an_earlier_run_is_never_reused(job):
    (job.stack / "tfplan").write_text("old")
    job("plan", "apply", STUB_INIT="1")

    assert not (job.stack / "tfplan").exists()


@needs_bash
def test_code_that_is_not_on_main_is_refused(job):
    result, calls = job("plan", "plan", STUB_HEAD="bbb")

    assert result.returncode == 1 and calls == []
    assert "main" in result.stderr


@needs_bash
def test_an_unknown_action_is_refused(job):
    for args in (("plan", "delete"), ("plan",), ("apply",), ()):
        result, calls = job(*args)
        assert result.returncode == 2 and calls == []


@needs_bash
def test_run_carries_out_the_saved_plan_and_says_it_is_billed(job):
    (job.stack / "tfplan").write_text("x")
    result, calls = job("run")

    assert result.returncode == 0, result.stderr
    assert calls[0] == "apply -no-color tfplan"
    assert "billed by the hour" in result.stdout
    # the second one only reads the new broker addresses into the state
    assert [c for c in calls[1:] if c.startswith("apply")] == [
        "apply -no-color -refresh-only -auto-approve"]


@needs_bash
def test_run_after_a_destroy_says_nothing_is_billed(job):
    (job.stack / "tfplan").write_text("x")
    result, _ = job("run", STUB_STATE="")

    assert "no longer billed" in result.stdout


@needs_bash
def test_run_without_a_plan_or_with_a_failing_apply_fails(job):
    result, calls = job("run")
    assert result.returncode == 1 and calls == []

    (job.stack / "tfplan").write_text("x")
    result, _ = job("run", STUB_APPLY="1")
    assert result.returncode == 1
    assert "billed" not in result.stdout


@needs_bash
def test_terraform_gets_the_role_and_the_state_bucket_of_this_account(job):
    job("plan", "plan")
    role = "arn:aws:iam::123456789012:role/gpnip-terraform-platform"
    backend = (job.stack / "backend.hcl").read_text()

    assert f"TF_VAR_platform_role_arn={role}" in job.log.read_text()
    assert "--network host" in job.log.read_text()
    assert role in backend and '"gpnip-tfstate-123456789012"' in backend
    assert "<account id>" not in backend
