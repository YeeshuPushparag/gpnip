"""The Airflow stack, its workflows and the role they run with."""
import json
import re
import subprocess
import sys
from pathlib import Path

import boto3
import hcl2
import pytest
from moto import mock_aws

ROOT = Path(__file__).resolve().parents[2]
STACK = ROOT / "terraform" / "airflow"
DAGS = ROOT / "airflow" / "dags"
BOOTSTRAP = (ROOT / "terraform" / "bootstrap" / "platform.tf").read_text(encoding="utf-8")
JOB = (ROOT / "jenkins" / "airflow.Jenkinsfile").read_text(encoding="utf-8")

sys.path.insert(0, str(DAGS))
import gpnip_aws  # noqa: E402


def clean(value):
    if isinstance(value, str):
        return value.strip('"')

    if isinstance(value, list):
        return [clean(v) for v in value]

    if isinstance(value, dict):
        return {clean(k): clean(v) for k, v in value.items()}

    return value


def load(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return clean(hcl2.load(handle))


def role_policy() -> dict:
    for block in load(ROOT / "terraform" / "airflow-role.tf")["data"]:
        if body := block.get("aws_iam_policy_document", {}).get("airflow"):
            return {s["sid"]: s for s in body["statement"]}

    raise AssertionError("no policy")


# ---- cost and safety ----

def test_airflow_is_small_and_never_adds_workers():
    text = (STACK / "main.tf").read_text(encoding="utf-8")

    assert re.search(r'"environment_class" \{[^}]*"mw1.small"', (STACK / "variables.tf").read_text(encoding="utf-8"))
    assert re.search(r"min_workers += 1\n", text) and re.search(r"max_workers += 1\n", text)


def test_everything_that_costs_money_is_deleted_with_the_stack():
    text = (STACK / "network.tf").read_text(encoding="utf-8")

    assert text.count('resource "aws_nat_gateway"') == 1 and text.count('resource "aws_eip"') == 1
    assert "nat_gateway" not in (ROOT / "terraform" / "modules" / "networking" / "main.tf").read_text(encoding="utf-8")
    assert "force_destroy = true" in (STACK / "main.tf").read_text(encoding="utf-8")


def test_the_subnets_do_not_overlap_the_foundations():
    used = [int(n) for n in re.findall(
        r"count\.index \+ (\d+)",
        (ROOT / "terraform" / "modules" / "networking" / "main.tf").read_text(encoding="utf-8"))]
    (ours,) = re.findall(r"count\.index \+ (\d+)", (STACK / "network.tf").read_text(encoding="utf-8"))

    assert all(abs(int(ours) - n) >= 2 for n in [0, *used])


def test_names_state_and_tag_are_ones_the_jenkins_role_may_use():
    backend = (STACK / "backend.tf").read_text(encoding="utf-8")
    key = re.search(r'airflow_state_key\s+= "([^"]+)"', BOOTSTRAP).group(1)

    assert f'"{key}"' in backend
    assert re.search(r'stack\s+= "platform"', (STACK / "versions.tf").read_text(encoding="utf-8"))
    assert "gpnip-airflow-${local.account_id}" in BOOTSTRAP
    assert '"${var.name}-airflow-${data.aws_caller_identity.current.account_id}"' in (
        STACK / "main.tf").read_text(encoding="utf-8")


def test_no_account_id_is_committed():
    for path in STACK.iterdir():
        if path.is_file():
            assert not re.search(r"\b\d{12}\b", path.read_text(encoding="utf-8")), path.name


# ---- the Jenkins job ----

def test_the_job_runs_this_stack_by_hand_and_asks_first():
    assert "GPNIP_STACK        = 'terraform/airflow'" in JOB
    assert "terraform/platform" not in JOB
    assert not re.search(r"triggers|cron|pollSCM|githubPush", JOB)
    assert re.search(r"choices: \['plan', 'apply', 'destroy'\]", JOB)
    assert JOB.index("stage('Approve')") < JOB.index("ci/platform.sh run")


@pytest.mark.skipif(sys.platform == "win32", reason="needs bash")
def test_the_script_refuses_unknown_stacks():
    result = subprocess.run(["bash", "ci/platform.sh", "plan", "plan"], cwd=ROOT, text=True,
                            capture_output=True, env={"PATH": "/usr/bin:/bin", "GPNIP_STACK": "terraform"})

    assert result.returncode == 2 and "unknown stack" in result.stderr


# ---- what Airflow may do ----

def test_airflow_runs_commands_on_the_generator_server_only():
    policy = role_policy()

    for sid in ("RunCommandOnGenerator", "SwitchGeneratorOnAndOff"):
        (condition,) = policy[sid]["condition"]
        assert condition["variable"] == "aws:ResourceTag/Name"
        assert condition["values"] == [gpnip_aws.GENERATOR]

    assert policy["RunCommandDocument"]["resources"][0].endswith("document/AWS-RunShellScript")


def test_airflow_cannot_change_data_or_permissions():
    actions = {a for s in role_policy().values() for a in s["actions"]}

    assert not [a for a in actions if a.startswith(("iam:", "sts:"))]
    assert not [a for a in actions if a.startswith("s3:") and not a.startswith(("s3:Get", "s3:List"))]


# ---- the workflow's steps ----

class Ssm:
    """Answers like Systems Manager: not registered, in progress, then finished."""

    class exceptions:
        class InvocationDoesNotExist(Exception):
            pass

    def __init__(self, status="Success", online_after=0):
        self.status, self.asked, self.pings, self.online_after = status, 0, 0, online_after

    def send_command(self, **request):
        self.request = request
        return {"Command": {"CommandId": "c-1"}}

    def get_command_invocation(self, CommandId, InstanceId):
        self.asked += 1

        if self.asked == 1:
            raise self.exceptions.InvocationDoesNotExist

        status = "InProgress" if self.asked == 2 else self.status
        return {"Status": status, "StandardOutputContent": "done", "StandardErrorContent": "why"}

    def describe_instance_information(self, Filters):
        self.pings += 1
        online = self.pings > self.online_after
        return {"InstanceInformationList": [{"PingStatus": "Online"}] if online else []}


class Ec2:
    def __init__(self, state="running", servers=1):
        self.state, self.servers, self.started = state, servers, []

    def describe_instances(self, Filters):
        one = {"InstanceId": "i-1", "State": {"Name": self.state}}
        return {"Reservations": [{"Instances": [one] * self.servers}]}

    def start_instances(self, InstanceIds):
        self.started += InstanceIds
        self.state = "running"


def nap(_):
    pass


def test_a_command_waits_for_the_result_and_shows_it(capsys):
    ssm = Ssm()

    assert gpnip_aws.run_on_generator(ssm, "i-1", "gpnip-check --batch 3", sleep=nap) == "done"
    assert ssm.request["Parameters"]["commands"] == ["gpnip-check --batch 3"]
    assert "gpnip-check --batch 3" in capsys.readouterr().out


def test_a_failed_command_fails_the_step(capsys):
    with pytest.raises(RuntimeError, match="ended with Failed"):
        gpnip_aws.run_on_generator(Ssm("Failed"), "i-1", "x", sleep=nap)

    assert "why" in capsys.readouterr().out


def test_a_stopped_server_is_started_and_waited_for():
    ec2, ssm = Ec2("stopped"), Ssm(online_after=3)

    assert gpnip_aws.start_generator(ec2, ssm, sleep=nap) == "i-1"
    assert ec2.started == ["i-1"] and ssm.pings == 4
    assert Ec2("running").started == []


def test_a_server_that_is_missing_or_never_ready_is_an_error():
    with pytest.raises(RuntimeError, match="found 0"):
        gpnip_aws.find_generator(Ec2(servers=0))

    with pytest.raises(RuntimeError, match="did not become ready"):
        gpnip_aws.start_generator(Ec2(), Ssm(online_after=999), sleep=nap)


@pytest.fixture
def s3(monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "test")

    with mock_aws():
        client = boto3.client("s3", region_name="ap-south-1")
        client.create_bucket(Bucket="data", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        yield client


def test_the_next_batch_follows_the_highest_one(s3):
    assert gpnip_aws.next_batch(s3, "data") == 1

    for key in ("runs/batch-002.json", "runs/batch-011.json", "runs/other.json"):
        s3.put_object(Bucket="data", Key=key, Body=b"{}")

    assert gpnip_aws.next_batch(s3, "data") == 12


def test_a_batch_is_complete_only_with_all_its_files(s3):
    files = {"historical/clearing/batch-003.jsonl": {}, "labels/batch-003.jsonl": {}}
    s3.put_object(Bucket="data", Key="runs/batch-003.json", Body=json.dumps({"files": files}).encode())
    s3.put_object(Bucket="data", Key="labels/batch-003.jsonl", Body=b"x")

    with pytest.raises(RuntimeError, match="historical/clearing/batch-003.jsonl"):
        gpnip_aws.check_batch_in_s3(s3, "data", 3)

    s3.put_object(Bucket="data", Key="historical/clearing/batch-003.jsonl", Body=b"x")
    assert gpnip_aws.check_batch_in_s3(s3, "data", 3) == 2


def test_the_workflow_uses_commands_the_server_has():
    text = (DAGS / "gpnip_new_batch.py").read_text(encoding="utf-8")
    server = (ROOT / "terraform" / "modules" / "generator-ec2" / "user_data.sh.tftpl").read_text(encoding="utf-8")
    commands = set(re.findall(r'f"(gpnip-\w+) --', text))

    assert commands == {"gpnip-generate", "gpnip-publish", "gpnip-check"}
    assert all(f"/usr/local/bin/{c} <<" in server for c in commands)


@pytest.mark.skipif(sys.platform == "win32", reason="Airflow does not run on Windows")
def test_the_workflow_loads_in_airflow():
    pytest.importorskip("airflow.sdk", reason="Airflow is not installed here")
    import gpnip_new_batch

    dag = gpnip_new_batch.gpnip_new_batch()
    order = ["generate", "check_s3", "publish", "check_kafka", "stop_server"]
    assert set(dag.task_ids) == {"start_server", "choose_batch", *order}

    for before, after in zip(order, order[1:]):
        assert after in dag.get_task(before).downstream_task_ids
