"""The Jenkins pipeline files agree with the rest of the project."""
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
JENKINSFILE = (ROOT / "Jenkinsfile").read_text(encoding="utf-8")
SCRIPTS = sorted((ROOT / "ci").glob("*.sh"))

# On Windows, "bash" is usually the WSL one, which cannot read Windows paths.
needs_bash = pytest.mark.skipif(
    shutil.which("bash") is None or sys.platform == "win32",
    reason="needs bash on Linux or macOS")


def test_jenkinsfile_only_calls_scripts_that_exist():
    called = re.findall(r"bash (ci/[\w.-]+\.sh)", JENKINSFILE)

    assert called, "the Jenkinsfile runs no scripts"
    for script in called:
        assert (ROOT / script).is_file(), f"{script} is missing"


def test_pipeline_pushes_the_repository_terraform_creates():
    repo = re.search(r"ECR_REPOSITORY\s*=\s*'([^']+)'", JENKINSFILE).group(1)
    terraform = (ROOT / "terraform" / "main.tf").read_text(encoding="utf-8")

    assert f'"{repo}"' in terraform


def test_pipeline_uses_the_terraform_region():
    region = re.search(r"AWS_DEFAULT_REGION\s*=\s*'([^']+)'", JENKINSFILE).group(1)
    variables = (ROOT / "terraform" / "variables.tf").read_text(encoding="utf-8")

    assert f'default     = "{region}"' in variables


def test_push_only_happens_on_main():
    push_stage = JENKINSFILE.split("stage('Push image')")[1]

    assert "branch 'main'" in push_stage.split("steps")[0]


def test_no_credentials_in_the_pipeline_files():
    text = JENKINSFILE + "".join(p.read_text(encoding="utf-8") for p in SCRIPTS)

    assert not re.search(r"(AKIA|ASIA)[0-9A-Z]{16}|dapi[0-9a-f]{8}", text)
    # A key may only be handed on from a variable, never written down.
    assert set(re.findall(r"aws_secret_access_key\S*", text, re.I)) <= {'AWS_SECRET_ACCESS_KEY="$KEY"'}


def test_jenkins_stores_only_the_login_to_databricks():
    names = re.findall(r"credentials\('([^']+)'\)", JENKINSFILE)

    assert names == ["gpnip-databricks-host", "gpnip-databricks-token"]
    assert JENKINSFILE.count("credentials(") == 2


@needs_bash
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_have_valid_shell_syntax(script):
    result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_stop_on_the_first_error(script):
    assert "set -euo pipefail" in script.read_text(encoding="utf-8")


def test_scripts_do_not_depend_on_the_executable_bit():
    # Windows commits drop it, so the pipeline always starts them with bash.
    assert not re.search(r"sh '(\./)?ci/", JENKINSFILE)


# ---- the image script, run against stand-ins for docker, aws and git ----

STUBS = {
    "docker": 'echo "docker $*" >> "$STUB_LOG"\n[ "$1" = login ] && cat > /dev/null\nexit 0\n',
    "git": (
        'case "$1" in\n'
        '  ls-tree) printf "100644 blob aaa\\tDockerfile\\n" ;;\n'
        '  hash-object) cat > /dev/null; echo 0123456789abcdef0123456789abcdef01234567 ;;\n'
        '  rev-parse) echo abc123def456 ;;\n'
        'esac\n'
    ),
    "aws": (
        'echo "aws $*" >> "$STUB_LOG"\n'
        'case "$1 $2" in\n'
        '  "sts get-caller-identity") echo 123456789012 ;;\n'
        '  "ecr describe-images") exit "${STUB_TAG_EXISTS:-1}" ;;\n'
        '  "ecr get-login-password") echo secret-token ;;\n'
        'esac\n'
    ),
}


@pytest.fixture
def stubbed(tmp_path):
    for name, body in STUBS.items():
        path = tmp_path / name
        path.write_text("#!/bin/bash\n" + body, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)

    log = tmp_path / "calls.log"
    log.write_text("")

    def run(command, tag_exists):
        env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}",
                   STUB_LOG=str(log), STUB_TAG_EXISTS="0" if tag_exists else "1",
                   AWS_DEFAULT_REGION="ap-south-1", ECR_REPOSITORY="gpnip-generator")
        result = subprocess.run(["bash", "ci/image.sh", command], cwd=ROOT,
                                env=env, capture_output=True, text=True)
        return result, log.read_text().splitlines()

    return run


@needs_bash
def test_build_makes_the_image_and_runs_a_simulation_in_it(stubbed):
    result, calls = stubbed("build", tag_exists=False)

    assert result.returncode == 0, result.stderr
    assert ("docker build --label git.commit=abc123def456 "
            "-t gpnip-generator:src-0123456789ab .") in calls
    assert any(c.startswith("docker run --rm gpnip-generator:src-0123456789ab simulation.run")
               for c in calls)
    assert any(c.endswith("producers.publish --help") for c in calls)
    assert not any(c.startswith("docker push") for c in calls)


@needs_bash
def test_build_is_skipped_when_ecr_already_has_the_image(stubbed):
    result, calls = stubbed("build", tag_exists=True)

    assert result.returncode == 0, result.stderr
    assert "skipping the build" in result.stdout
    assert not any(c.startswith("docker") for c in calls)


@needs_bash
def test_push_logs_in_and_pushes_the_commit_tag(stubbed):
    result, calls = stubbed("push", tag_exists=False)
    image = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/gpnip-generator:src-0123456789ab"

    assert result.returncode == 0, result.stderr
    assert f"docker push {image}" in calls
    assert not any("secret-token" in c for c in calls), "password must go through stdin"


@needs_bash
def test_push_skips_a_tag_that_is_already_in_ecr(stubbed):
    result, calls = stubbed("push", tag_exists=True)

    assert result.returncode == 0, result.stderr
    assert not any(c.startswith("docker push") for c in calls)
    assert "already in ECR" in result.stdout


@needs_bash
def test_unknown_command_fails(stubbed):
    result, _ = stubbed("deploy", tag_exists=False)

    assert result.returncode == 2


# ---- the tag follows the image's contents, using real git ----

@pytest.fixture
def project(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git is not installed")

    """A throwaway git project with the files the image is built from."""
    (tmp_path / "ci").mkdir()
    shutil.copy(ROOT / "ci" / "image.sh", tmp_path / "ci" / "image.sh")
    for name, text in {
        "Dockerfile": "FROM python:3.12-slim\n",
        ".dockerignore": "tests\n",
        "requirements/generator.txt": "Faker\n",
        "simulation/run.py": "print(1)\n",
        "producers/publish.py": "print(1)\n",
        "schemas/a.json": "{}\n",
        "README.md": "hello\n",
        "tests/test_a.py": "x = 1\n",
        "Jenkinsfile": "// a\n",
    }.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "first")

    def tag():
        out = subprocess.run(["bash", "ci/image.sh", "tag"], cwd=tmp_path,
                             check=True, capture_output=True, text=True)
        return out.stdout.strip()

    def change(name, text):
        (tmp_path / name).write_text(text)
        git("add", "-A")
        git("commit", "-qm", f"change {name}")

    return tag, change


@needs_bash
@pytest.mark.parametrize("name", ["README.md", "tests/test_a.py", "Jenkinsfile",
                                  "ci/README.md"])
def test_tag_ignores_files_that_are_not_in_the_image(project, name):
    tag, change = project
    before = tag()

    change(name, "# edited\n")

    assert tag() == before


@needs_bash
@pytest.mark.parametrize("name", ["simulation/run.py", "producers/publish.py", "schemas/a.json", "Dockerfile",
                                  ".dockerignore", "requirements/generator.txt"])
def test_tag_changes_when_a_file_in_the_image_changes(project, name):
    tag, change = project
    before = tag()

    change(name, "# edited\n")

    after = tag()
    assert after != before
    assert re.fullmatch(r"src-[0-9a-f]{12}", after)


@needs_bash
def test_tag_follows_new_files_in_the_image_folders(project):
    tag, change = project
    before = tag()

    change("simulation/new_module.py", "x = 2\n")

    assert tag() != before


def test_the_test_container_gets_git_before_the_tests_run():
    # The slim Python image has none, and the tag tests build real git projects.
    script = (ROOT / "ci" / "run-tests.sh").read_text(encoding="utf-8")

    assert "apt-get install" in script and " git" in script
    assert script.index("apt-get install") < script.index("pytest")
