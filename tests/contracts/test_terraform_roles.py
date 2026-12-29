"""The two Terraform roles keep to their own side.

``gpnip-terraform`` (a person's machine) must not reach MSK, and
``gpnip-terraform-platform`` (Jenkins) must not reach anything but
Kafka, Airflow, the generator server and the network they need. Terraform is not run here; the policies are read from the .tf files.
"""
import re
from pathlib import Path

import hcl2
import pytest

TERRAFORM = Path(__file__).resolve().parents[2] / "terraform"
BOOTSTRAP = TERRAFORM / "bootstrap"


def clean(value):
    """hcl2 keeps the quotes on strings (depending on version); drop them."""
    if isinstance(value, str):
        return value.strip('"')

    if isinstance(value, list):
        return [clean(v) for v in value]

    if isinstance(value, dict):
        return {clean(k): clean(v) for k, v in value.items()}

    return value


def policy(path: Path, name: str) -> list[dict]:
    """The statements of one aws_iam_policy_document."""
    with path.open(encoding="utf-8") as handle:
        parsed = clean(hcl2.load(handle))

    for block in parsed["data"]:
        body = block.get("aws_iam_policy_document", {}).get(name)

        if body:
            return body["statement"]

    raise AssertionError(f"no policy document {name} in {path}")


LAPTOP = policy(BOOTSTRAP / "main.tf", "terraform_permissions")
PLATFORM = policy(BOOTSTRAP / "platform.tf", "platform_permissions")
TRUST = policy(BOOTSTRAP / "platform.tf", "platform_trust")
JENKINS = policy(TERRAFORM / "modules" / "jenkins-ec2" / "main.tf", "platform")


def allowed(statements) -> set:
    return {a for s in statements if s.get("effect", "Allow") == "Allow" for a in s["actions"]}


def by_sid(statements, sid) -> dict:
    return next(s for s in statements if s["sid"] == sid)


def test_the_laptop_role_has_no_kafka_permissions():
    assert not [a for a in allowed(LAPTOP) if a.startswith(("kafka", "*"))]


def test_the_laptop_role_cannot_change_either_terraform_role():
    denies = [s for s in LAPTOP if s.get("effect") == "Deny"]

    assert len(denies) == 1
    assert {r.rsplit("/", 1)[1] for r in denies[0]["resources"]} == {
        "gpnip-terraform", "${local.platform_role_name}",
    }
    # every way it could change a role it is otherwise allowed to manage
    changes = {a for a in allowed(LAPTOP) if a.startswith("iam:") and "Role" in a
               and a.split(":")[1].startswith(("Put", "Update", "Attach", "Detach", "Delete"))}
    assert changes <= set(denies[0]["actions"])


def test_only_the_jenkins_role_can_use_the_platform_role():
    assert len(TRUST) == 1
    (condition,) = TRUST[0]["condition"]

    assert condition["test"] == "ArnEquals"
    assert condition["variable"] == "aws:PrincipalArn"
    assert [v.rsplit(":", 1)[1] for v in condition["values"]] == ["role/gpnip-jenkins"]


def test_jenkins_may_switch_to_the_platform_role_and_no_other():
    assert allowed(JENKINS) == {"sts:AssumeRole"}
    assert [r.strip("${}") for s in JENKINS for r in s["resources"]] == ["var.platform_role_arn"]

    # the root builds the ARN from the same name bootstrap gives the role
    name = 'platform_role_name = "gpnip-terraform-platform"'
    assert name in (BOOTSTRAP / "platform.tf").read_text(encoding="utf-8")
    assert ':role/gpnip-terraform-platform"' in (TERRAFORM / "main.tf").read_text(encoding="utf-8")


def test_the_platform_role_touches_only_its_own_services():
    services = {a.split(":")[0] for a in allowed(PLATFORM)}

    assert services == {"s3", "kafka", "kafka-cluster", "airflow", "iam", "kms", "ec2", "ssm"}


def test_the_platform_role_never_reads_or_writes_messages():
    actions = {a for a in allowed(PLATFORM) if a.startswith("kafka-cluster:")}

    assert actions and not [a for a in actions if "Data" in a or "*" in a]


def test_the_platform_role_uses_only_its_own_state_file():
    for statement in PLATFORM:
        if statement["sid"] in ("OwnStateFile", "ReleaseStateLock"):
            assert all(re.search(r"\$\{local\.(platform|airflow|server)_state_key\}", r)
                       for r in statement["resources"])
        elif statement["sid"] == "AirflowBucket":
            assert all(":::gpnip-airflow-" in r for r in statement["resources"])
        elif statement["sid"] != "ListStateBucket":
            assert not any(a.startswith("s3:") for a in statement["actions"])

    assert by_sid(PLATFORM, "ListStateBucket")["actions"] == ["s3:ListBucket"]
    assert all(r.endswith(".tflock") for r in by_sid(PLATFORM, "ReleaseStateLock")["resources"])


def test_the_platform_role_hands_over_only_the_two_roles_its_stacks_use():
    passing = [s for s in PLATFORM if "iam:PassRole" in s["actions"]]

    assert {s["resources"][0].rsplit("/", 1)[1]: s["condition"][0]["values"] for s in passing} == {
        "gpnip-airflow": by_sid(PLATFORM, "AirflowRole")["condition"][0]["values"],
        "gpnip-generator": ["ec2.amazonaws.com"],
    }
    assert all(len(s["resources"]) == 1 for s in passing)
    assert all(s["condition"][0]["variable"] == "iam:PassedToService" for s in passing)


def test_network_changes_depend_on_the_stack_tag():
    assert by_sid(PLATFORM, "CreateTaggedNetwork")["condition"][0]["variable"].startswith("aws:RequestTag/")
    assert by_sid(PLATFORM, "ChangeOwnNetwork")["condition"][0]["variable"].startswith("aws:ResourceTag/")


def test_an_address_that_is_already_detached_does_not_stop_a_destroy():
    # AWS checks this call against "*/*" once the gateway is gone (seen on 24 Dec 2026).
    detach = by_sid(PLATFORM, "DetachAddress")

    assert detach["actions"] == ["ec2:DisassociateAddress"]
    assert detach["resources"] == ["${local.ec2_arn}:*/*"] and "condition" not in detach
    assert "ec2:ReleaseAddress" in by_sid(PLATFORM, "ChangeOwnNetwork")["actions"]


def test_everything_the_platform_role_can_do_anywhere_is_read_only():
    for statement in PLATFORM:
        if "*" in statement["resources"]:
            verbs = {a.split(":")[1] for a in statement["actions"]}
            assert all(v.startswith(("Describe", "List", "Get")) for v in verbs), statement["sid"]


@pytest.mark.parametrize("sid, variable", [
    ("CreateTaggedSecurityGroup", "aws:RequestTag/"),
    ("ChangeOwnSecurityGroup", "aws:ResourceTag/"),
    ("TagWhenCreating", "ec2:CreateAction"),
])
def test_security_group_changes_depend_on_the_stack_tag(sid, variable):
    (condition,) = by_sid(PLATFORM, sid)["condition"]

    assert condition["variable"].startswith(variable)
