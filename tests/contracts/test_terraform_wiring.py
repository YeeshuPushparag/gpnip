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


def test_the_generator_gets_the_repository_the_pipeline_pushes():
    call = CALLS["generator"]

    assert "gpnip-generator" in call["image_repository_url"]


# ---- the generator server's start-up script ----

TEMPLATE = (MODULES / "generator-ec2" / "user_data.sh.tftpl").read_text(encoding="utf-8")
SAMPLE = {"region": "ap-south-1", "registry": "123456789012.dkr.ecr.ap-south-1.amazonaws.com",
          "repository": "gpnip-generator", "bucket": "gpnip-data-123456789012"}


def render() -> str:
    text = TEMPLATE

    for key, value in SAMPLE.items():
        text = text.replace("${" + key + "}", value)

    return text


def test_start_up_script_uses_only_variables_the_module_supplies():
    main = (MODULES / "generator-ec2" / "main.tf").read_text(encoding="utf-8")
    supplied = set(re.findall(r"^\s+(\w+)\s+=\s+(?:var|local)\.", main.split("templatefile")[1].split("})")[0],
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


@pytest.mark.skipif(shutil.which("bash") is None or __import__("sys").platform == "win32",
                    reason="needs bash on Linux or macOS")
def test_the_generate_command_inside_it_has_valid_shell_syntax(tmp_path):
    body = render().split("<<'SCRIPT'\n")[1].split("\nSCRIPT\n")[0]
    script = tmp_path / "gpnip-generate"
    script.write_text(body, encoding="utf-8")
    result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr


def test_the_generate_command_uploads_what_it_generated_to_the_data_bucket():
    body = render()

    assert "simulation.run --out /data" in body
    assert "simulation.upload" in body and "--bucket gpnip-data-123456789012" not in body
    assert '--bucket "$BUCKET"' in body and "BUCKET=gpnip-data-123456789012" in body


# ---- the generator's permissions cover what the uploader does ----

def test_generator_role_can_do_what_the_uploader_does_and_no_more():
    text = (MODULES / "generator-ec2" / "main.tf").read_text(encoding="utf-8")
    policy = text.split('data "aws_iam_policy_document" "access"')[1].split('resource "aws_iam_role_policy"')[0]
    # head_object, upload_file (multipart) -> these actions
    for action in ("s3:ListBucket", "s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload",
                   "ecr:GetAuthorizationToken", "ecr:BatchGetImage", "ecr:DescribeImages"):
        assert action in policy

    # a data generator has no business deleting data or pushing images
    for action in ("s3:DeleteObject", "s3:*", "ecr:PutImage", "ecr:InitiateLayerUpload", '"iam:'):
        assert action not in policy
