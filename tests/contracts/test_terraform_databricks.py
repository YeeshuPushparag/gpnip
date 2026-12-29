"""Databricks may read the payment topics and do nothing else."""
import re
from pathlib import Path

import hcl2

ROOT = Path(__file__).resolve().parents[2]
TERRAFORM = ROOT / "terraform"
GUIDE = (ROOT / "docs" / "operations" / "databricks-kafka.md").read_text(encoding="utf-8")


def clean(value):
    if isinstance(value, str):
        return value.strip('"')

    if isinstance(value, list):
        return [clean(v) for v in value]

    if isinstance(value, dict):
        return {clean(k): clean(v) for k, v in value.items()}

    return value


with (TERRAFORM / "databricks.tf").open(encoding="utf-8") as handle:
    PARSED = clean(hcl2.load(handle))

POLICIES = {name: {s["sid"]: s for s in body["statement"]}
            for block in PARSED["data"] for name, body in block["aws_iam_policy_document"].items()}


def test_the_role_reads_payment_topics_and_cannot_write_or_manage():
    policy = POLICIES["databricks"]
    actions = {a for s in policy.values() for a in s["actions"]}

    assert actions == {
        "sts:AssumeRole", "kafka-cluster:Connect", "kafka-cluster:DescribeCluster",
        "kafka-cluster:DescribeTopic", "kafka-cluster:ReadData",
        "kafka-cluster:DescribeGroup", "kafka-cluster:AlterGroup",
    }
    assert policy["ReadPaymentTopics"]["resources"][0].endswith(":topic/gpnip-kafka/*/payment.*")
    assert not [s for s in policy.values() if "*" in s["resources"]]


def test_only_our_databricks_credential_and_the_role_itself_can_use_it():
    trust = POLICIES["databricks_trust"]
    assert set(trust) == {"UnityCatalog", "Itself"}

    (external,) = trust["UnityCatalog"]["condition"]
    assert external["variable"] == "sts:ExternalId"
    assert "var.databricks_external_id" in external["values"][0]

    (itself,) = trust["Itself"]["condition"]
    assert (itself["test"], itself["variable"]) == ("ArnEquals", "aws:PrincipalArn")
    assert "each.value" in itself["values"][0]


def test_the_s3_role_only_reads_the_files_and_the_labels():
    policy = POLICIES["databricks_s3"]

    assert {a for s in policy.values() for a in s["actions"]} == {
        "sts:AssumeRole", "s3:GetBucketLocation", "s3:ListBucket", "s3:GetObject"}
    assert [r.split("}")[-1] for r in policy["ReadTheTwoFolders"]["resources"]] == [
        "/historical/*", "/labels/*"]

    (condition,) = policy["ListTheTwoFolders"]["condition"]
    assert condition["variable"] == "s3:prefix"
    assert condition["values"] == ["historical", "historical/*", "labels", "labels/*"]


def test_the_labels_are_not_in_the_folder_of_the_daily_job():
    # Two folders, two external locations: loading the one never brings in the other.
    for notebook in (TERRAFORM.parent / "databricks" / "notebooks" / "bronze").glob("*.py"):
        assert "labels" not in notebook.read_text(encoding="utf-8")


def test_the_files_databricks_needs_are_where_the_role_may_read():
    from simulation.upload.s3 import MANIFEST_KEY, WORLD_FILES, world_key

    assert all(world_key(name).startswith("historical/") for name in WORLD_FILES)
    assert not MANIFEST_KEY.startswith("historical/")


def test_each_role_trusts_itself_and_not_the_other():
    text = (TERRAFORM / "databricks.tf").read_text(encoding="utf-8")

    assert re.search(r'"databricks" \{\n  name .*\n  assume_role_policy = .*databricks_trust\["kafka"\]', text)
    assert re.search(r'"databricks_s3" \{\n  name .*\n  assume_role_policy = .*databricks_trust\["s3"\]', text)


def test_the_external_id_is_never_committed():
    assert "*.tfvars" in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()

    for path in (TERRAFORM / "variables.tf", TERRAFORM / "terraform.tfvars.example"):
        assert re.search(r'databricks_external_id[^#]*?"0000"', path.read_text(encoding="utf-8"), re.S)


def test_the_guide_uses_the_names_terraform_creates():
    text = (TERRAFORM / "databricks.tf").read_text(encoding="utf-8")
    assert re.search(r'databricks_role_name\s+= "gpnip-databricks"', text)
    assert re.search(r'databricks_s3_role_name\s+= "gpnip-databricks-s3"', text)
    assert "role/gpnip-databricks" in GUIDE
    assert GUIDE.count("gpnip_kafka") >= 2
    assert "bootstrap_brokers_public" in (TERRAFORM / "platform" / "outputs.tf").read_text(encoding="utf-8")
