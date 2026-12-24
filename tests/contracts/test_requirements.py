import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# import name -> package that provides it
PACKAGE_OF = {"faker": "faker", "jsonschema": "jsonschema",
              "boto3": "boto3", "botocore": "boto3",
              "confluent_kafka": "confluent-kafka",
              "aws_msk_iam_sasl_signer": "aws-msk-iam-sasl-signer-python"}

# the project's own packages, all copied into the image
OWN = {"simulation", "producers"}


def requirement_names(path: Path) -> set[str]:
    names = set()

    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()

        if not line or line.startswith("-"):
            continue

        names.add(re.split(r"[<>=!~\[; ]", line, maxsplit=1)[0].lower())

    return names


def third_party_imports() -> set[str]:
    found = set()

    for path in (p for package in sorted(OWN) for p in (ROOT / package).rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules = [node.module.split(".")[0]]
            else:
                continue

            found.update(
                m for m in modules
                if m not in sys.stdlib_module_names and m not in OWN
            )

    return found


def test_generator_requirements_cover_every_import():
    imports = third_party_imports()
    required = requirement_names(ROOT / "requirements" / "generator.txt")

    unknown = imports - set(PACKAGE_OF)
    assert not unknown, f"Map new imports to a package here and in generator.txt: {unknown}"

    missing = {PACKAGE_OF[m] for m in imports} - required
    assert not missing, f"Add to requirements/generator.txt: {missing}"


def test_generator_requirements_have_no_test_tools():
    required = requirement_names(ROOT / "requirements" / "generator.txt")

    assert not required & {"pytest", "moto"}


def test_dev_requirements_include_the_generator_ones():
    text = (ROOT / "requirements" / "dev.txt").read_text(encoding="utf-8")

    assert "-r generator.txt" in text
    assert {"pytest", "moto"} <= requirement_names(ROOT / "requirements" / "dev.txt")


def test_old_requirement_files_still_work():
    assert "-r requirements/generator.txt" in (ROOT / "requirements.txt").read_text()
    assert "-r requirements/dev.txt" in (ROOT / "requirements-dev.txt").read_text()


# ---- Dockerfile (cannot be built in CI here; check its contents) ----

def test_dockerfile_installs_only_generator_requirements():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "COPY requirements/generator.txt" in text
    assert "pip install -r requirements/generator.txt" in text
    assert "dev.txt" not in text
    assert "COPY simulation/" in text and "COPY schemas/" in text
    assert "COPY producers/" in text


def test_dockerfile_runs_as_non_root_without_credentials():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "USER gpnip" in text
    assert text.index("USER gpnip") < text.index("ENTRYPOINT")
    assert "AWS_" not in text
    assert 'ENTRYPOINT ["python", "-m"]' in text


def test_dockerignore_keeps_data_state_and_secrets_out_of_the_image():
    lines = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()

    for pattern in (".git", "data", "terraform", "*.tfstate*", "*.jsonl", "tests"):
        assert pattern in lines


def test_the_files_the_dockerfile_copies_exist():
    for relative in ("requirements/generator.txt", "simulation", "producers", "schemas/events"):
        assert (ROOT / relative).exists()
