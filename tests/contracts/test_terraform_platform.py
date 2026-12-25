"""The Kafka stack fits the simulator and the role that runs it.

A topic missing here, or a name the Jenkins role does not cover, would otherwise
show up only after a cluster has been created and paid for.
"""
import re
from pathlib import Path

import hcl2

from simulation.driver.domains import EVENT_DOMAINS, topic_of

TERRAFORM = Path(__file__).resolve().parents[2] / "terraform"
PLATFORM = TERRAFORM / "platform"
ROLE = (TERRAFORM / "bootstrap" / "platform.tf").read_text(encoding="utf-8")


def clean(value):
    """hcl2 keeps the quotes on strings (depending on version); drop them."""
    if isinstance(value, str):
        return value.strip('"')

    if isinstance(value, list):
        return [clean(v) for v in value]

    if isinstance(value, dict):
        return {clean(k): clean(v) for k, v in value.items()}

    return value


def load(name: str) -> dict:
    with (PLATFORM / name).open(encoding="utf-8") as handle:
        return clean(hcl2.load(handle))


def resource(name: str, kind: str) -> dict:
    for block in load(name)["resource"]:
        if kind in block:
            (body,) = [v for k, v in block[kind].items() if k != "__is_block__"]
            return body

    raise AssertionError(f"no {kind} in {name}")


def default(variable: str):
    for block in load("variables.tf")["variable"]:
        if variable in block:
            return block[variable]["default"]

    raise AssertionError(f"no variable {variable}")


CLUSTER = resource("main.tf", "aws_msk_cluster")
TOPIC = resource("topics.tf", "aws_msk_topic")
SETTINGS = dict(
    line.strip().split("=", 1)
    for line in (PLATFORM / "main.tf").read_text(encoding="utf-8")
    .split("<<-EOT\n")[1].split("EOT")[0].strip().splitlines()
)


def test_there_is_one_topic_for_every_event_domain():
    (settings,) = load("topics.tf")["locals"]
    domains = settings["topic_domains"]

    assert sorted(domains) == sorted(EVENT_DOMAINS)
    assert [TOPIC["name"].replace("${each.key}", d) for d in domains] == [topic_of(d) for d in domains]


def test_topics_are_created_only_by_terraform():
    assert SETTINGS["auto.create.topics.enable"] == "false"


def test_copies_fit_the_number_of_brokers_and_one_may_be_down():
    brokers = int(CLUSTER["number_of_broker_nodes"])

    assert int(TOPIC["replication_factor"]) == brokers == 2

    for setting in ("default.replication.factor", "offsets.topic.replication.factor",
                    "transaction.state.log.replication.factor"):
        assert int(SETTINGS[setting]) == brokers

    for setting in ("min.insync.replicas", "transaction.state.log.min.isr"):
        assert int(SETTINGS[setting]) < brokers


def test_the_small_broker_runs_a_version_that_supports_it():
    # AWS refuses kafka.t3.small in KRaft mode; 3.9 is the last with ZooKeeper.
    assert default("broker_instance_type") == "kafka.t3.small"
    assert CLUSTER["kafka_version"] == "3.9.x"


def test_clients_log_in_with_iam_over_tls_and_nothing_else():
    (auth,) = CLUSTER["client_authentication"]
    (transit,) = CLUSTER["encryption_info"][0]["encryption_in_transit"]

    assert auth["unauthenticated"] in (False, "false")
    assert {k for k in auth["sasl"][0] if k != "__is_block__"} == {"iam"}
    assert transit["client_broker"] == "TLS"


def test_only_the_generator_server_reaches_the_brokers_by_default():
    group = resource("main.tf", "aws_security_group")
    (rule,) = group["ingress"]

    assert (int(rule["from_port"]), int(rule["to_port"])) == (9098, 9098)
    assert [g.strip("${}") for g in rule["security_groups"]] == ["data.aws_security_group.generator.id"]
    assert "cidr_blocks" not in rule and "ipv6_cidr_blocks" not in rule

    # the only other rule exists only while public access is on
    (extra,) = group["dynamic"]
    assert "var.public_access ?" in extra["ingress"]["for_each"]
    (content,) = extra["ingress"]["content"]
    assert (int(content["from_port"]), int(content["to_port"])) == (9198, 9198)


def test_public_access_is_off_unless_it_is_asked_for():
    assert default("public_access") in (False, "false")
    (access,) = CLUSTER["broker_node_group_info"][0]["connectivity_info"][0]["public_access"]
    assert re.search(r'var\.public_access \? "SERVICE_PROVIDED_EIPS" : "DISABLED"', access["type"])


def test_names_are_ones_the_jenkins_role_may_manage():
    assert default("name") == "gpnip"
    assert CLUSTER["cluster_name"] == "${var.name}-kafka"
    assert resource("main.tf", "aws_msk_configuration")["name"] == "${var.name}-kafka"

    for kind in ("cluster", "configuration", "topic"):
        assert f":{kind}/gpnip*/*" in ROLE


def test_the_provider_sets_the_tag_the_jenkins_role_requires():
    (provider,) = load("versions.tf")["provider"]
    tags = provider["aws"]["default_tags"][0]["tags"]
    key, value = re.search(r'platform_tag = \{ key = "(\w+)", value = "(\w+)" \}', ROLE).groups()

    assert tags[key] == value


def test_the_state_file_is_the_one_the_jenkins_role_may_write():
    backend = (PLATFORM / "backend.tf").read_text(encoding="utf-8")
    key = re.search(r'platform_state_key = "([^"]+)"', ROLE).group(1)

    assert f'"{key}"' in backend
    assert "foundation.tfstate" not in backend


def test_no_account_id_is_committed():
    for path in PLATFORM.iterdir():
        if path.is_file():
            assert not re.search(r"\b\d{12}\b", path.read_text(encoding="utf-8")), path.name


def test_the_foundation_names_what_this_stack_looks_up():
    networking = (TERRAFORM / "modules" / "networking" / "main.tf").read_text(encoding="utf-8")
    generator = (TERRAFORM / "modules" / "generator-access" / "main.tf").read_text(encoding="utf-8")

    assert 'Name = "${var.name}-vpc"' in networking
    assert 'Name = "${var.name}-public-${' in networking
    assert re.search(r'name\s+= "\$\{var\.name\}-generator"', generator)
