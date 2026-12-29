"""The Airflow stack, its workflows and the role they run with."""
import http.server
import json
import re
import subprocess
import sys
import threading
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
import gpnip_databricks  # noqa: E402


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


def test_a_nightly_run_switches_the_server_off_and_makes_up_for_no_missed_night():
    text = (DAGS / "gpnip_new_batch.py").read_text(encoding="utf-8")

    assert 'CronTriggerTimetable("0 2 * * *", timezone="Asia/Kolkata")' in text
    assert "catchup=False" in text and "start_date=" not in text
    assert '"stop_server": Param(True' in text


# ---- the last step: the Databricks job ----

class Databricks:
    """Answers like the Jobs API: a run that goes through the given states."""

    def __init__(self, *states, jobs=("gpnip_lakehouse",)):
        self.states, self.jobs, self.sent = list(states), jobs, []

    def __call__(self, method, path, values):
        if path.endswith("/jobs/list"):
            return {"jobs": [{"job_id": n, "settings": {"name": name}} for n, name in enumerate(self.jobs, 7)]}

        if path.endswith("/run-now"):
            self.sent.append(values)
            return {"run_id": 99}

        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]

        if isinstance(state, Exception):
            raise state

        return {"state": state, "run_page_url": "https://run",
                "tasks": [{"task_key": "checks", "state": state}]}


RUNNING = {"life_cycle_state": "RUNNING"}
SUCCESS = {"life_cycle_state": "TERMINATED", "result_state": "SUCCESS"}
FAILED = {"life_cycle_state": "TERMINATED", "result_state": "FAILED", "state_message": "checks failed"}


def run_job(databricks, attempt="run-1/1", **options):
    return gpnip_databricks.run_job(databricks, "gpnip_lakehouse", attempt, sleep=nap, **options)


def test_the_job_is_started_once_and_waited_for(capsys):
    databricks = Databricks(RUNNING, RUNNING, SUCCESS)

    assert run_job(databricks) == "https://run"
    assert [sent["job_id"] for sent in databricks.sent] == [7]
    assert capsys.readouterr().out.count("checks ") == 2, "every state is shown once"


@pytest.mark.parametrize("end", [FAILED, {"life_cycle_state": "SKIPPED"}, {"life_cycle_state": "INTERNAL_ERROR"}])
def test_a_job_that_does_not_succeed_fails_the_workflow(end):
    with pytest.raises(RuntimeError, match="gpnip_lakehouse ended with .*https://run"):
        run_job(Databricks(RUNNING, end))


def test_a_short_break_of_the_connection_is_no_failure():
    assert run_job(Databricks(RUNNING, ConnectionError("503"), OSError("no route"), SUCCESS))

    with pytest.raises(ConnectionError):
        run_job(Databricks(ConnectionError("503")))


def test_a_job_that_never_ends_is_an_error():
    with pytest.raises(RuntimeError, match="still running after 60 seconds"):
        run_job(Databricks(RUNNING), timeout=60)


def test_a_new_try_gets_a_new_run_and_a_repeated_request_does_not():
    databricks = Databricks(SUCCESS)

    for attempt in ("run-1/1", "run-1/1", "run-1/2"):
        run_job(databricks, attempt)

    first, same, second = (sent["idempotency_token"] for sent in databricks.sent)
    assert first == same != second and len(first) <= 64


@pytest.mark.parametrize("jobs", [(), ("gpnip_lakehouse_copy",), ("gpnip_lakehouse", "gpnip_lakehouse")])
def test_the_job_is_not_guessed(jobs):
    with pytest.raises(RuntimeError, match="expected one Databricks job"):
        run_job(Databricks(SUCCESS, jobs=jobs))


@pytest.fixture
def workspace():
    """A real web server, and the encrypted login that points to it."""
    asked = []

    class Handler(http.server.BaseHTTPRequestHandler):
        code = 200

        def answer(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            asked.append((self.command, self.path, self.headers["Authorization"], body))
            self.send_response(Handler.code)
            self.end_headers()
            self.wfile.write(b'{"ok": true}')

        do_GET = do_POST = answer

        def log_message(self, *_):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    class Store:
        def get_parameter(self, Name, WithDecryption):
            assert Name == gpnip_databricks.LOGIN and WithDecryption
            login = {"host": f"http://127.0.0.1:{server.server_port}/", "token": "secret-token"}
            return {"Parameter": {"Value": json.dumps(login)}}

    yield gpnip_databricks.connect(Store()), Handler, asked
    server.shutdown()


def test_the_login_is_used_for_every_call(workspace, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    call, _, asked = workspace

    assert call("GET", "/api/x", {"name": "a b"}) == call("POST", "/api/y", {"job_id": 7}) == {"ok": True}
    assert asked == [("GET", "/api/x?name=a+b", "Bearer secret-token", b""),
                     ("POST", "/api/y", "Bearer secret-token", b'{"job_id": 7}')]


@pytest.mark.parametrize("code, error, message", [
    (403, PermissionError, "ACTION = apply"), (503, ConnectionError, "503"), (400, RuntimeError, "400"),
])
def test_an_error_says_what_to_do_and_never_shows_the_token(workspace, monkeypatch, code, error, message):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    call, handler, _ = workspace
    handler.code = code

    with pytest.raises(error, match=message) as found:
        call("GET", "/api/x", {})

    assert "secret-token" not in str(found.value)


def test_only_airflow_reads_the_login_and_only_jenkins_writes_it():
    (parameter,) = role_policy()["ReadDatabricksLogin"]["resources"]
    script = (ROOT / "ci" / "airflow-login.sh").read_text(encoding="utf-8")

    assert parameter.endswith(f"parameter{gpnip_databricks.LOGIN}")
    assert f'PARAMETER="{gpnip_databricks.LOGIN}"' in script
    assert role_policy()["ReadDatabricksLogin"]["actions"] == ["ssm:GetParameter"]
    assert "ssm:GetParameter" not in BOOTSTRAP and 'parameter/gpnip/airflow/*"' in BOOTSTRAP


def test_the_job_hands_over_the_login_and_takes_it_back():
    store, remove = JOB.split("stage('Databricks login')")[1].split("stage('Remove login')")

    assert JOB.index("ci/platform.sh run") < JOB.index("airflow-login.sh store")
    assert "params.ACTION == 'apply'" in store and "params.ACTION == 'destroy'" in remove
    assert JOB.count("credentials(") == 2 and "credentials(" not in JOB.split("stage('Databricks login')")[0]


AWS = r"""#!/bin/bash
echo "$AWS_SESSION_TOKEN: $*" >> "$STUB_LOG"
case "$*" in
  *get-caller-identity*) echo 123456789012 ;;
  *assume-role*) printf 'ID\tKEY\tSESSION\n' ;;
  *put-parameter*) cat "$(sed 's#.*file://##' <<<"$*")" > "$STUB_LOG.request" ;;
  *delete-parameter*) echo "$STUB_ERROR" >&2; [ -z "$STUB_ERROR" ] ;;
esac
"""


@pytest.fixture
def login_script(tmp_path):
    (tmp_path / "aws").write_text(AWS, encoding="utf-8")
    (tmp_path / "aws").chmod(0o755)
    (tmp_path / "python3").symlink_to(sys.executable)
    log = tmp_path / "log"

    def run(action, **env):
        result = subprocess.run(
            ["bash", "ci/airflow-login.sh", action], cwd=ROOT, text=True, capture_output=True,
            env={"PATH": f"{tmp_path}:/usr/bin:/bin", "STUB_LOG": str(log), "STUB_ERROR": "",
                 "TMPDIR": str(tmp_path), "DATABRICKS_HOST": "https://workspace",
                 "DATABRICKS_TOKEN": "secret-token", **env})
        return result, log.read_text() if log.exists() else "", Path(f"{log}.request")

    return run


@pytest.mark.skipif(sys.platform == "win32", reason="needs bash")
def test_the_token_is_stored_encrypted_and_never_on_a_command_line(login_script, tmp_path):
    result, log, request = login_script("store")

    assert result.returncode == 0, result.stderr
    assert "secret-token" not in log + result.stdout + result.stderr
    assert "SESSION: ssm put-parameter" in log
    saved = json.loads(request.read_text())
    assert (saved["Name"], saved["Type"], saved["Overwrite"]) == (gpnip_databricks.LOGIN, "SecureString", True)
    assert json.loads(saved["Value"]) == {"host": "https://workspace", "token": "secret-token"}
    assert not list(tmp_path.glob("tmp.*")), "the file with the token is deleted"


@pytest.mark.skipif(sys.platform == "win32", reason="needs bash")
@pytest.mark.parametrize("error, code", [("", 0), ("ParameterNotFound", 0), ("AccessDenied", 1)])
def test_removing_the_login_can_be_repeated(login_script, error, code):
    assert login_script("remove", STUB_ERROR=error)[0].returncode == code


def test_the_workflow_uses_commands_the_server_has():
    text = (DAGS / "gpnip_new_batch.py").read_text(encoding="utf-8")
    server = (ROOT / "terraform" / "generator" / "user_data.sh.tftpl").read_text(encoding="utf-8")
    commands = set(re.findall(r'f"(gpnip-\w+) --', text))

    assert commands == {"gpnip-generate", "gpnip-publish", "gpnip-check"}
    assert all(f"/usr/local/bin/{c} <<" in server for c in commands)


@pytest.mark.skipif(sys.platform == "win32", reason="Airflow does not run on Windows")
def test_the_workflow_loads_in_airflow():
    pytest.importorskip("airflow.sdk", reason="Airflow is not installed here")
    import gpnip_new_batch

    dag = gpnip_new_batch.gpnip_new_batch()
    order = ["generate", "check_s3", "publish", "check_kafka", "stop_server"]
    assert dag.start_date is None and dag.catchup is False
    assert set(dag.task_ids) == {"start_server", "choose_batch", "run_databricks", *order}
    assert dag.get_task("check_kafka").downstream_task_ids == {"stop_server", "run_databricks"}

    for before, after in zip(order, order[1:]):
        assert after in dag.get_task(before).downstream_task_ids
