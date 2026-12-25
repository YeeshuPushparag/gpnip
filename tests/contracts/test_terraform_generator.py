"""The generator server's stack fits the foundation, the Jenkins role and Airflow."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STACK = ROOT / "terraform" / "generator"
MAIN = (STACK / "main.tf").read_text(encoding="utf-8")
ROLE = (ROOT / "terraform" / "bootstrap" / "platform.tf").read_text(encoding="utf-8")
JOB = (ROOT / "jenkins" / "generator.Jenkinsfile").read_text(encoding="utf-8")

sys.path.insert(0, str(ROOT / "airflow" / "dags"))
import gpnip_aws  # noqa: E402


def statement(sid: str) -> str:
    return re.split(r"\n  statement \{", ROLE.split(f'"{sid}"')[1])[0]


def default(variable: str) -> str:
    text = (STACK / "variables.tf").read_text(encoding="utf-8")
    return re.search(rf'"{variable}" \{{.*?default\s+= "?([^"\n]+)', text, re.S).group(1)


def test_the_foundation_no_longer_creates_a_generator_server():
    module = ROOT / "terraform" / "modules" / "generator-access"

    assert "aws_instance" not in "".join(p.read_text(encoding="utf-8") for p in module.glob("*.tf"))


def test_the_server_uses_what_the_foundation_named():
    access = (ROOT / "terraform" / "modules" / "generator-access" / "main.tf").read_text(encoding="utf-8")
    profile = access.split('resource "aws_iam_instance_profile" "generator"')[1]

    assert 'name = "${var.name}-generator"' in profile
    assert 'iam_instance_profile   = "${var.name}-generator"' in MAIN
    assert re.search(r'data "aws_security_group" "generator" \{\s+name\s+= "\$\{var\.name\}-generator"', MAIN)


def test_airflow_finds_the_server_by_its_name():
    assert 'tags = { Name = "${var.name}-generator" }' in MAIN
    assert f"{default('name')}-generator" == gpnip_aws.GENERATOR


def test_containers_on_the_server_can_read_its_role():
    assert 'http_tokens   = "required"' in MAIN
    assert "http_put_response_hop_limit = 2" in MAIN


def test_a_stopped_server_or_a_newer_image_does_not_replace_it():
    ignored = MAIN.split("ignore_changes = [")[1].split("]")[0]

    assert "ami," in ignored and "associate_public_ip_address," in ignored


def test_the_stack_does_not_switch_the_server_on_or_off():
    # Airflow and the console do; Terraform would undo it at the next apply.
    assert "aws_ec2_instance_state" not in MAIN


def test_state_and_tag_are_ones_the_jenkins_role_may_use():
    key = re.search(r'server_state_key\s+= "([^"]+)"', ROLE).group(1)

    assert f'"{key}"' in (STACK / "backend.tf").read_text(encoding="utf-8")
    assert re.search(r'stack\s+= "platform"', (STACK / "versions.tf").read_text(encoding="utf-8"))


def test_the_jenkins_role_starts_servers_only_with_the_tag_and_the_generators_role():
    text = statement("StartNewGenerator")

    assert "aws:RequestTag/${local.platform_tag.key}" in text
    assert "ec2:InstanceProfile" in text and "instance-profile/gpnip-generator" in text
    # and no other statement allows a server without those conditions
    assert "instance/*" not in statement("NewGeneratorParts")


def test_the_jenkins_role_may_tag_the_server_and_its_disk_while_creating_them():
    # Terraform tags both in the same request; AWS refuses all of it if one is missing.
    text = statement("TagWhenCreating")

    assert "}:instance/*" in text and "}:volume/*" in text
    assert '"RunInstances"' in text


def test_the_jenkins_role_changes_only_servers_with_the_tag():
    text = statement("ChangeOwnServer")

    assert "ec2:TerminateInstances" in text and "aws:ResourceTag/${local.platform_tag.key}" in text
    assert ROLE.count("ec2:TerminateInstances") == 1


def test_the_job_runs_this_stack_by_hand_and_asks_first():
    assert "GPNIP_STACK        = 'terraform/generator'" in JOB
    assert "terraform/airflow" not in JOB and "terraform/platform" not in JOB
    assert not re.search(r"triggers|cron|pollSCM|githubPush", JOB)
    assert re.search(r"choices: \['plan', 'apply', 'destroy'\]", JOB)
    assert JOB.index("stage('Approve')") < JOB.index("ci/platform.sh run")
    assert "terraform/generator)" in (ROOT / "ci" / "platform.sh").read_text(encoding="utf-8")


def test_no_account_id_is_committed():
    for path in STACK.iterdir():
        if path.is_file():
            assert not re.search(r"\b\d{12}\b", path.read_text(encoding="utf-8")), path.name
