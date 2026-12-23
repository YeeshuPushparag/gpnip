import re
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from simulation.download.cli import main as download_main
from simulation.download.world import ABSENT, DOWNLOADED, NO_MANIFEST, PRESENT, fetch_world
from simulation.driver.world import WorldConfig, load_or_create_world
from simulation.run import main as run_main
from simulation.upload.cli import main as upload_main
from simulation.upload.s3 import MANIFEST_KEY, plan_upload, plan_world, upload_items

BUCKET = "gpnip-test"
FLAGS = ["--customers", "60", "--cards", "90", "--merchants", "20",
         "--transactions", "300"]
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    out = tmp_path_factory.mktemp("first-server")

    assert run_main(["--out", str(out), *FLAGS]) == 0

    return out


@pytest.fixture
def s3():
    with mock_aws():
        client = boto3.client("s3", region_name="ap-south-1")
        client.create_bucket(
            Bucket=BUCKET,
            CreateBucketConfiguration={"LocationConstraint": "ap-south-1"},
        )

        yield client


@pytest.fixture
def uploaded(dataset, s3):
    assert upload_main(["--bucket", BUCKET, "--out", str(dataset)], client=s3) == 0

    return s3


def test_the_manifest_is_uploaded_with_the_world(dataset):
    keys = [item.key for item in plan_world(dataset)]

    assert keys[-1] == MANIFEST_KEY == "world/manifest.json"
    assert "historical/customers/customers.jsonl" in keys


def test_a_new_server_gets_the_same_world_files(dataset, uploaded, tmp_path):
    second = tmp_path / "second-server"

    assert fetch_world(uploaded, BUCKET, second) == DOWNLOADED

    for name in ("customers", "cards", "merchants", "terminals", "manifest"):
        suffix = "json" if name == "manifest" else "jsonl"
        assert (second / "world" / f"{name}.{suffix}").read_bytes() == (
            (dataset / "world" / f"{name}.{suffix}").read_bytes()
        )

    assert not (second / ".world-download").exists()


def test_the_downloaded_world_is_reused_not_rebuilt(uploaded, tmp_path):
    second = tmp_path / "second-server"
    fetch_world(uploaded, BUCKET, second)

    world, created = load_or_create_world(
        second / "world",
        WorldConfig(customers=60, cards=90, merchants=20),
    )

    assert created is False
    assert len(world["customers"]) == 60


def test_a_second_server_adds_a_batch_and_the_world_is_skipped_not_refused(uploaded, tmp_path):
    second = tmp_path / "second-server"
    fetch_world(uploaded, BUCKET, second)

    assert run_main(["--out", str(second), *FLAGS, "--batch", "2"]) == 0

    result = upload_items(uploaded, BUCKET, plan_upload(second))

    assert any(key.endswith("customers.jsonl") for key in result["skipped"])
    assert MANIFEST_KEY in result["skipped"]
    assert any("batch-002" in key for key in result["uploaded"])
    assert not any("batch-001" in key for key in result["uploaded"])


def test_a_world_already_on_disk_is_left_alone(dataset, uploaded):
    before = (dataset / "world" / "customers.jsonl").read_bytes()

    assert fetch_world(uploaded, BUCKET, dataset) == PRESENT
    assert (dataset / "world" / "customers.jsonl").read_bytes() == before


def test_no_world_in_s3_is_not_an_error(s3, tmp_path, capsys):
    assert fetch_world(s3, BUCKET, tmp_path) == ABSENT
    assert not (tmp_path / "world").exists()
    assert download_main(["--bucket", BUCKET, "--out", str(tmp_path)], client=s3) == 0
    assert "a new one will be created" in capsys.readouterr().out


def test_world_files_without_a_manifest_are_reported_for_what_they_are(uploaded, tmp_path, capsys):
    uploaded.delete_object(Bucket=BUCKET, Key=MANIFEST_KEY)

    assert fetch_world(uploaded, BUCKET, tmp_path) == NO_MANIFEST
    assert download_main(["--bucket", BUCKET, "--out", str(tmp_path)], client=uploaded) == 0
    assert "older version" in capsys.readouterr().out


def test_an_incomplete_world_in_s3_is_an_error_and_leaves_nothing_behind(uploaded, tmp_path, capsys):
    uploaded.delete_object(Bucket=BUCKET, Key="historical/cards/cards.jsonl")

    assert download_main(["--bucket", BUCKET, "--out", str(tmp_path)], client=uploaded) == 1
    assert "incomplete" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []


def test_a_file_that_does_not_match_its_checksum_is_refused_and_leaves_nothing(uploaded, tmp_path):
    key = "historical/merchants/merchants.jsonl"
    head = uploaded.head_object(Bucket=BUCKET, Key=key)
    uploaded.put_object(Bucket=BUCKET, Key=key, Body=b"{}\n", Metadata=head["Metadata"])

    with pytest.raises(ValueError, match="checksum"):
        fetch_world(uploaded, BUCKET, tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_an_object_with_no_stored_checksum_cannot_be_verified(uploaded, tmp_path):
    key = "historical/terminals/terminals.jsonl"
    uploaded.put_object(Bucket=BUCKET, Key=key, Body=b"{}\n")

    with pytest.raises(ValueError, match="no stored checksum"):
        fetch_world(uploaded, BUCKET, tmp_path)


def test_a_half_made_world_folder_is_not_silently_replaced(uploaded, tmp_path):
    (tmp_path / "world").mkdir()
    (tmp_path / "world" / "customers.jsonl").write_text("{}\n")

    with pytest.raises(ValueError, match="no manifest.json"):
        fetch_world(uploaded, BUCKET, tmp_path)

    assert (tmp_path / "world" / "customers.jsonl").read_text() == "{}\n"


def test_the_prefix_is_honoured(dataset, s3, tmp_path):
    upload_main(["--bucket", BUCKET, "--out", str(dataset), "--prefix", "demo"], client=s3)

    assert fetch_world(s3, BUCKET, tmp_path / "a") == ABSENT
    assert fetch_world(s3, BUCKET, tmp_path / "b", "demo") == DOWNLOADED


def test_faker_is_pinned_exactly_so_a_rebuilt_image_makes_the_same_world():
    text = (ROOT / "requirements" / "generator.txt").read_text()

    assert re.search(r"^Faker==\d+\.\d+\.\d+$", text, re.M)
