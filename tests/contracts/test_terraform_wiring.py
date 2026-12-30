"""The Terraform root and its modules agree with each other.

Terraform itself is not run in the tests, so these catch the common wiring
mistakes: a module missing a required input, an argument the module does not
declare, a reference to an output that does not exist, a template variable that
is never supplied.
"""
import re
import shutil
import subprocess
from pathlib import Path

import hcl2
import pytest

from producers import daily, gateway
from simulation.pool import cli as pool_cli

ROOT = Path(__file__).resolve().parents[2]
TERRAFORM = ROOT / "terraform"
MODULES = TERRAFORM / "modules"


def unquote(label: str) -> str:
    return label.strip('"')


def parse(folder: Path) -> dict:
    """All blocks of a folder's .tf files, merged by block type."""
    merged: dict = {}

    for path in sorted(folder.glob("*.tf")):
        with path.open(encoding="utf-8") as handle:
            for kind, blocks in hcl2.load(handle).items():
                merged.setdefault(kind, []).extend(blocks if isinstance(blocks, list) else [blocks])

    return merged


def labelled(blocks: list) -> dict:
    """[{'"name"': {...}}] -> {'name': {...}}"""
    result = {}

    for block in blocks:
        for label, body in block.items():
            result[unquote(label)] = body

    return result


def module_declarations(name: str) -> tuple[dict, set]:
    parsed = parse(MODULES / name)
    return labelled(parsed.get("variable", [])), set(labelled(parsed.get("output", [])))


ROOT_PARSED = parse(TERRAFORM)
CALLS = labelled(ROOT_PARSED["module"])
META = {"source", "count", "for_each", "depends_on", "providers", "version", "__is_block__"}


def call_args(call: dict) -> set:
    return set(call) - META


def module_folder(call: dict) -> str:
    return unquote(call["source"]).removeprefix("./modules/")


def test_every_module_call_points_at_an_existing_folder():
    for name, call in CALLS.items():
        assert (MODULES / module_folder(call)).is_dir(), f"module {name}: no such folder"


def test_every_module_folder_is_used_by_the_root():
    used = {module_folder(call) for call in CALLS.values()}
    folders = {p.name for p in MODULES.iterdir() if p.is_dir()}

    assert folders <= used, f"unused module folders: {sorted(folders - used)}"


@pytest.mark.parametrize("name", sorted(CALLS))
def test_module_gets_every_required_input_and_nothing_unknown(name):
    variables, _ = module_declarations(module_folder(CALLS[name]))
    passed = call_args(CALLS[name])
    required = {v for v, body in variables.items() if "default" not in body}

    assert required <= passed, f"{name} is missing: {sorted(required - passed)}"
    assert passed <= set(variables), f"{name} passes unknown: {sorted(passed - set(variables))}"


def test_every_module_output_the_root_uses_exists():
    text = "".join(p.read_text(encoding="utf-8") for p in TERRAFORM.glob("*.tf"))

    for module, output in re.findall(r"\bmodule\.(\w+)\.(\w+)", text):
        _, outputs = module_declarations(module_folder(CALLS[module]))
        assert output in outputs, f"module.{module}.{output} does not exist"


# ---- the generator server's start-up script ----

GENERATOR = TERRAFORM / "generator"  # a stack of its own, run by Jenkins
TEMPLATE = (GENERATOR / "user_data.sh.tftpl").read_text(encoding="utf-8")
SAMPLE = {"region": "ap-south-1", "registry": "123456789012.dkr.ecr.ap-south-1.amazonaws.com",
          "repository": "gpnip-generator", "bucket": "gpnip-data-123456789012",
          "cluster": "gpnip-kafka"}


def render() -> str:
    text = TEMPLATE

    for key, value in SAMPLE.items():
        text = text.replace("${" + key + "}", value)

    return text


def test_start_up_script_uses_only_variables_the_stack_supplies():
    main = (GENERATOR / "main.tf").read_text(encoding="utf-8")
    supplied = set(re.findall(r"^\s+(\w+)\s+= ", main.split("templatefile")[1].split("})")[0],
                   re.M))

    assert set(re.findall(r"\$\{(\w+)\}", TEMPLATE)) <= supplied
    assert set(SAMPLE) == supplied


def test_start_up_script_has_no_unfilled_placeholders_once_rendered():
    assert "${" not in render()
    assert "%{" not in TEMPLATE


@pytest.mark.skipif(shutil.which("bash") is None or __import__("sys").platform == "win32",
                    reason="needs bash on Linux or macOS")
def test_rendered_start_up_script_has_valid_shell_syntax(tmp_path):
    script = tmp_path / "user_data.sh"
    script.write_text(render(), encoding="utf-8")
    result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr


def embedded(name: str) -> str:
    """The file written by ``cat > <path> <<'NAME'`` inside the start-up script."""
    return render().split(f"<<'{name}'\n")[1].split(f"\n{name}\n")[0] + "\n"


needs_bash = pytest.mark.skipif(
    shutil.which("bash") is None or __import__("sys").platform == "win32",
    reason="needs bash on Linux or macOS",
)


@needs_bash
@pytest.mark.parametrize("name", ["COMMON", "GENERATE", "UPLOAD", "PUBLISH", "CHECK", "POOL", "DAILY", "LIVE"])
def test_each_embedded_script_has_valid_shell_syntax(tmp_path, name):
    script = tmp_path / name
    script.write_text(embedded(name), encoding="utf-8")
    result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr


def test_the_start_up_script_installs_the_commands_and_their_library():
    body = render()

    for path in ("/usr/local/lib/gpnip/common.sh", "/usr/local/bin/gpnip-generate",
                 "/usr/local/bin/gpnip-upload", "/usr/local/bin/gpnip-publish",
                 "/usr/local/bin/gpnip-check", "/usr/local/bin/gpnip-pool",
                 "/usr/local/bin/gpnip-daily", "/usr/local/bin/gpnip-live",
                 "/usr/local/lib/gpnip/compose.yml"):
        assert f"cat > {path} <<" in body

    for command in ("generate", "upload", "publish", "check", "pool", "daily", "live"):
        assert f"chmod 755 /usr/local/bin/gpnip-{command}" in body

    assert "BUCKET=gpnip-data-123456789012" in body


# The commands are run for real with stand-ins for docker and aws that record
# what they are asked to do.

STUB = """#!/bin/bash
echo "$(basename "$0") $*" >> "$GPNIP_LOG"
case "$(basename "$0") $1" in
  "aws ecr")
    case "$2" in
      get-login-password) echo secret-token ;;
      describe-images) echo "${STUB_TAG-src-newest}" ;;
    esac ;;
  "docker login") cat > /dev/null ;;
  "docker compose") echo "image $GPNIP_IMAGE" >> "$GPNIP_LOG"; exit "${STUB_COMPOSE-0}" ;;
  "docker container") exit "${STUB_CONTAINER-0}" ;;
  "docker run")
    if [ -n "${STUB_FAIL-}" ] && printf '%s' "$*" | grep -q -- "$STUB_FAIL"; then exit 1; fi ;;
esac
"""


@pytest.fixture
def server(tmp_path):
    """The commands, installed in a temporary 'server' with stub tools."""
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "common.sh").write_text(embedded("COMMON"), encoding="utf-8")
    tools = tmp_path / "bin"
    tools.mkdir()

    for name in ("docker", "aws"):
        (tools / name).write_text(STUB, encoding="utf-8")
        (tools / name).chmod(0o755)

    for name, marker in (("gpnip-generate", "GENERATE"), ("gpnip-upload", "UPLOAD"),
                         ("gpnip-publish", "PUBLISH"), ("gpnip-check", "CHECK"),
                         ("gpnip-pool", "POOL"), ("gpnip-daily", "DAILY"), ("gpnip-live", "LIVE")):
        text = embedded(marker).replace("/usr/local/lib/gpnip", str(lib))
        (tools / name).write_text(text, encoding="utf-8")
        (tools / name).chmod(0o755)

    log = tmp_path / "log"
    log.write_text("")

    def run(command, *args, **env):
        environment = {"PATH": f"{tools}:/usr/bin:/bin", "GPNIP_LOG": str(log),
                       "TMPDIR": str(tmp_path), **env}
        result = subprocess.run([str(tools / command), *args], capture_output=True,
                                text=True, env=environment)
        lines = [line for line in log.read_text().splitlines() if line.startswith("docker run")]

        return result, lines

    return run


def programs(lines):
    return [line.split(" simulation.")[1].split()[0] for line in lines]


@needs_bash
def test_generate_downloads_the_world_then_generates_then_uploads(server):
    result, runs = server("gpnip-generate", "--transactions", "5000", "--batch", "3")

    assert result.returncode == 0, result.stderr
    assert programs(runs) == ["download", "run", "upload"]
    assert "--transactions 5000 --batch 3" in runs[1]
    assert all("gpnip-generator:src-newest" in line for line in runs)
    assert all("-v /var/gpnip/data:/data" in line for line in runs)
    assert "--bucket gpnip-data-123456789012" in runs[0] + runs[2]


@needs_bash
def test_a_failed_download_stops_before_anything_is_generated(server):
    result, runs = server("gpnip-generate", "--transactions", "5", STUB_FAIL="simulation.download")

    assert result.returncode != 0
    assert programs(runs) == ["download"]


@needs_bash
def test_a_failed_upload_says_how_to_retry_without_regenerating(server):
    result, runs = server("gpnip-generate", "--transactions", "5", STUB_FAIL="simulation.upload")

    assert result.returncode == 1
    assert programs(runs) == ["download", "run", "upload"]
    assert "sudo gpnip-upload" in result.stderr


@needs_bash
def test_upload_command_only_uploads_and_passes_its_options_on(server):
    result, runs = server("gpnip-upload", "--dry-run", "--batches", "3")

    assert result.returncode == 0, result.stderr
    assert programs(runs) == ["upload"]
    assert runs[0].endswith("--out /data --dry-run --batches 3")


@needs_bash
def test_the_tag_comes_from_the_environment_or_the_newest_image(server, tmp_path):
    _, runs = server("gpnip-upload")
    assert "gpnip-generator:src-newest" in runs[0]

    log = (tmp_path / "log").read_text()
    assert "aws ecr describe-images" in log

    (tmp_path / "log").write_text("")
    _, runs = server("gpnip-upload", GPNIP_TAG="src-pinned")
    assert "gpnip-generator:src-pinned" in runs[0]
    assert "describe-images" not in (tmp_path / "log").read_text()


@needs_bash
def test_an_empty_registry_is_an_error_not_an_image_called_none(server):
    result, runs = server("gpnip-upload", STUB_TAG="None")

    assert result.returncode == 1 and runs == []
    assert "no image found" in result.stderr


@needs_bash
def test_the_registry_password_goes_through_stdin_and_never_the_command_line(server, tmp_path):
    server("gpnip-upload")
    log = (tmp_path / "log").read_text()

    assert "secret-token" not in log
    assert "docker login --username AWS --password-stdin" in log


# ---- the Kafka commands, run through Docker Compose ----

@needs_bash
def test_live_starts_once_in_the_background_and_comes_back_by_itself(server, tmp_path):
    result, runs = server("gpnip-live", "start", "--payments", "200", "400")
    log = (tmp_path / "log").read_text()

    assert result.returncode == 0, result.stderr
    assert len(runs) == 1, "the gateway needs the pool, not the world"
    assert " -d --name gpnip-live " in runs[0] and "--restart unless-stopped" in runs[0]
    assert log.index("docker stop gpnip-live") < log.index("docker run -d"), "never two of them"
    assert runs[0].split(" producers.gateway ")[1] == (
        "--bucket gpnip-data-123456789012 --region ap-south-1 --cluster gpnip-kafka "
        "--state /data/gateway --payments 200 400")


@needs_bash
@pytest.mark.parametrize("name, program, parser", [
    ("LIVE", "producers.gateway", gateway.build_parser), ("POOL", "simulation.pool", pool_cli.build_parser),
    ("DAILY", "producers.daily", daily.build_parser),
])
def test_the_options_of_the_commands_are_known_to_their_programs(name, program, parser):
    options = set(re.findall(r"(--[a-z]+)", embedded(name).split(program)[1].split("\n    echo")[0]))
    assert options and options <= {o for action in parser()._actions for o in action.option_strings}


@needs_bash
def test_the_daily_files_are_delivered_for_the_day_asked(server):
    result, (run,) = server("gpnip-daily", "--date", "2026-12-31")

    assert result.returncode == 0, result.stderr
    assert run.split(" producers.daily ")[1] == (
        "--bucket gpnip-data-123456789012 --region ap-south-1 --date 2026-12-31")


@needs_bash
def test_a_pool_is_made_from_the_world_in_s3(server):
    result, runs = server("gpnip-pool", "--payments", "2000")

    assert result.returncode == 0, result.stderr
    assert "simulation.download" in runs[0]
    assert runs[1].split(" simulation.pool ")[1] == (
        "--bucket gpnip-data-123456789012 --region ap-south-1 --world /data/world --payments 2000")


@needs_bash
@pytest.mark.parametrize("arguments, code", [(["stop"], 0), (["status"], 0), ([], 2), (["restart"], 2)])
def test_live_can_be_stopped_and_looked_at(server, arguments, code):
    result, runs = server("gpnip-live", *arguments)
    assert (result.returncode, runs) == (code, [])


@needs_bash
def test_stopping_when_nothing_runs_is_no_error(server, tmp_path):
    result, _ = server("gpnip-live", "stop", STUB_CONTAINER="1")

    assert result.returncode == 0 and "No live payments" in result.stdout
    assert "docker stop" not in (tmp_path / "log").read_text()


def compose_service(name: str) -> str:
    return embedded("COMPOSE").split(f"\n  {name}:\n")[1].split("\n\n")[0]


@needs_bash
@pytest.mark.parametrize("command", ["publish", "check"])
def test_kafka_commands_run_their_service_with_the_pulled_image(server, tmp_path, command):
    result, runs = server(f"gpnip-{command}", "--batch", "3")
    log = (tmp_path / "log").read_text().splitlines()
    image = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/gpnip-generator:src-newest"

    assert result.returncode == 0, result.stderr
    assert runs == []  # Compose starts it, not docker run
    assert log[-3] == f"docker pull {image}"
    assert log[-2].endswith(f"compose.yml run --rm -T {command} --batch 3")
    assert log[-1] == f"image {image}"


@needs_bash
@pytest.mark.parametrize("command", ["publish", "check"])
def test_a_failing_kafka_program_fails_the_command(server, command):
    result, _ = server(f"gpnip-{command}", "--batch", "3", STUB_COMPOSE="1")

    assert result.returncode == 1


@pytest.mark.parametrize("name", ["publish", "check"])
def test_each_service_starts_a_program_that_exists_with_options_it_knows(name):
    service = compose_service(name)
    entrypoint = re.search(r"entrypoint: \[(.+)\]", service).group(1).split(", ")
    program, options = entrypoint[2], entrypoint[3:]

    assert entrypoint[:2] == ["python", "-m"]
    assert (ROOT / (program.replace(".", "/") + ".py")).is_file()

    from producers.options import build_parser
    args = build_parser(program, "").parse_args([*options, "--batch", "3"])
    assert (args.bucket, args.region, args.cluster) == (
        SAMPLE["bucket"], SAMPLE["region"], SAMPLE["cluster"])
    assert "image: $GPNIP_IMAGE" in service and "pull_policy: never" in service


def test_compose_is_one_fixed_version_checked_before_it_is_installed_and_last():
    body = render()

    assert re.search(r"COMPOSE_VERSION=v\d+\.\d+\.\d+\n", body)
    assert re.search(r"COMPOSE_SHA256=[0-9a-f]{64}\n", body)
    # a failed download must not stop the other commands from being written
    order = [body.index(text) for text in (
        "chmod 755 /usr/local/bin/gpnip-check", "curl -fsSL", "sha256sum -c -", "install -m 755")]
    assert order == sorted(order)


def generator_kafka_policy() -> dict:
    documents = [block["aws_iam_policy_document"] for block in _hcl("generator-access")["data"]
                 if "aws_iam_policy_document" in block]
    (policy,) = [d["kafka"] for d in documents if "kafka" in d]

    return {s["sid"]: s for s in policy["statement"]}


def _hcl(module: str) -> dict:
    def clean(value):
        if isinstance(value, str):
            return value.strip('"')
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, dict):
            return {clean(k): clean(v) for k, v in value.items()}
        return value

    return clean(parse(MODULES / module))


def test_generator_role_can_use_the_payment_topics_and_not_manage_them():
    policy = generator_kafka_policy()
    actions = {a for s in policy.values() for a in s["actions"]}

    assert {"kafka-cluster:Connect", "kafka-cluster:WriteDataIdempotently", "kafka-cluster:WriteData",
            "kafka-cluster:ReadData", "kafka-cluster:DescribeTopic", "kafka-cluster:AlterGroup",
            "kafka-cluster:DescribeGroup", "kafka:ListClustersV2", "kafka:GetBootstrapBrokers"} <= actions

    for word in ("*", "CreateTopic", "DeleteTopic", "AlterTopic", "AlterCluster", "DeleteCluster"):
        assert not [a for a in actions if word in a], word

    (topics,) = policy["PaymentTopics"]["resources"]
    assert topics.endswith(":topic/${var.kafka_cluster_name}/*/payment.*")
    assert [sid for sid, s in policy.items() if "*" in s["resources"]] == ["FindBrokers"]


def test_generator_role_covers_the_names_the_programs_use():
    from producers.check import READING
    from producers.options import build_parser

    (group,) = generator_kafka_policy()["CheckGroup"]["resources"]
    variables = (MODULES / "generator-access" / "variables.tf").read_text(encoding="utf-8")
    cluster = re.search(r'"kafka_cluster_name".*?default\s+= "([^"]+)"', variables, re.S).group(1)

    assert group.endswith("/" + READING["group.id"])
    assert cluster == build_parser("x", "").get_default("cluster") == SAMPLE["cluster"]


# ---- the generator's permissions cover what the uploader does ----

def test_generator_role_can_do_what_the_uploader_does_and_no_more():
    text = (MODULES / "generator-access" / "main.tf").read_text(encoding="utf-8")
    policy = text.split('data "aws_iam_policy_document" "access"')[1].split('resource "aws_iam_role_policy"')[0]
    # head_object, upload_file (multipart) -> these actions
    for action in ("s3:ListBucket", "s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload",
                   "ecr:GetAuthorizationToken", "ecr:BatchGetImage", "ecr:DescribeImages"):
        assert action in policy

    # a data generator has no business deleting data or pushing images
    for action in ("s3:DeleteObject", "s3:*", "ecr:PutImage", "ecr:InitiateLayerUpload", '"iam:'):
        assert action not in policy
