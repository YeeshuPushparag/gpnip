import hashlib
import json

import boto3
import pytest
from moto import mock_aws

from simulation.run import main as run_main
from simulation.upload.cli import main as upload_main
from simulation.upload.s3 import (
    completed_batches,
    plan_batch,
    plan_upload,
    sha256_of,
    upload_items,
)

BUCKET = "gpnip-test"
ARGS = ["--customers", "60", "--cards", "90", "--merchants", "20",
        "--transactions", "300"]


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    out = tmp_path_factory.mktemp("dataset")

    assert run_main(["--out", str(out), *ARGS, "--batches", "2"]) == 0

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


def keys(client, prefix=""):
    pages = client.get_paginator("list_objects_v2").paginate(
        Bucket=BUCKET, Prefix=prefix
    )

    return sorted(o["Key"] for page in pages for o in page.get("Contents", []))


# ---------------------------------- planning --------------------------------

def test_completed_batches_are_found(dataset, tmp_path):
    assert completed_batches(dataset) == [1, 2]
    assert completed_batches(tmp_path) == []


def test_plan_follows_the_spec_layout(dataset):
    items = plan_upload(dataset)
    found = [i.key for i in items]

    for name in ("customers", "cards", "merchants", "terminals"):
        assert f"historical/{name}/{name}.jsonl" in found

    assert "historical/authorizations/batch-001.jsonl" in found
    assert "historical/transactions/batch-002.jsonl" in found
    assert "labels/batch-001.jsonl" in found
    assert "runs/batch-002.json" in found

    # Ground truth never sits under historical/.
    assert not any(k.startswith("historical/") and "labels" in k for k in found)
    assert len(found) == len(set(found))


def test_the_summary_is_last_in_each_batch(dataset):
    items = plan_batch(dataset, 1)

    assert items[-1].key == "runs/batch-001.json"
    assert all(not i.key.startswith("runs/") for i in items[:-1])


def test_prefix_is_applied_to_every_key(dataset):
    items = plan_upload(dataset, "demo/run1/")

    assert all(i.key.startswith("demo/run1/") for i in items)


def test_batches_can_be_chosen_and_world_skipped(dataset):
    items = plan_upload(dataset, batches=[2], include_world=False)

    assert items and all("batch-002" in i.key for i in items)

    with pytest.raises(ValueError, match="Batch 7"):
        plan_upload(dataset, batches=[7])


def test_an_unfinished_batch_is_not_uploaded(dataset, tmp_path):
    import shutil

    copy = tmp_path / "copy"
    shutil.copytree(dataset, copy)
    (copy / "runs" / "batch-002.json").unlink()

    assert all("batch-002" not in i.key for i in plan_upload(copy))

    with pytest.raises(ValueError, match="not complete"):
        plan_batch(copy, 2)


def test_a_file_changed_after_the_run_is_refused(dataset, tmp_path):
    import shutil

    copy = tmp_path / "copy"
    shutil.copytree(dataset, copy)
    target = copy / "historical" / "settlements" / "batch-001.jsonl"
    target.write_text(target.read_text() + "{}\n")

    with pytest.raises(ValueError, match="checksum"):
        plan_upload(copy)


def test_a_missing_file_is_refused(dataset, tmp_path):
    import shutil

    copy = tmp_path / "copy"
    shutil.copytree(dataset, copy)
    (copy / "labels" / "batch-001.jsonl").unlink()

    with pytest.raises(ValueError, match="missing"):
        plan_upload(copy)

    shutil.rmtree(copy / "world")

    with pytest.raises(ValueError, match="World file"):
        plan_upload(copy, batches=[2])


# ---------------------------------- uploading -------------------------------

def test_upload_copies_every_file_with_its_checksum(dataset, s3):
    items = plan_upload(dataset)
    result = upload_items(s3, BUCKET, items)

    assert len(result["uploaded"]) == len(items)
    assert result["skipped"] == []
    assert keys(s3) == sorted(i.key for i in items)

    for item in items:
        head = s3.head_object(Bucket=BUCKET, Key=item.key)
        body = s3.get_object(Bucket=BUCKET, Key=item.key)["Body"].read()

        assert head["Metadata"]["sha256"] == item.sha256
        assert hashlib.sha256(body).hexdigest() == item.sha256
        assert head["ServerSideEncryption"] == "AES256"


def test_uploading_twice_skips_everything(dataset, s3):
    items = plan_upload(dataset)
    upload_items(s3, BUCKET, items)
    again = upload_items(s3, BUCKET, items)

    assert again["uploaded"] == []
    assert len(again["skipped"]) == len(items)
    assert again["bytes"] == 0


def test_a_new_batch_uploads_only_the_new_files(dataset, s3):
    upload_items(s3, BUCKET, plan_upload(dataset, batches=[1]))
    result = upload_items(s3, BUCKET, plan_upload(dataset))

    assert result["uploaded"]
    assert all("batch-002" in k for k in result["uploaded"])


def test_different_content_in_s3_is_never_overwritten(dataset, s3):
    items = plan_upload(dataset)
    victim = next(i for i in items if i.key.endswith("clearing/batch-001.jsonl"))

    s3.put_object(Bucket=BUCKET, Key=victim.key, Body=b"other",
                  Metadata={"sha256": "0" * 64})

    with pytest.raises(ValueError, match="never overwritten"):
        upload_items(s3, BUCKET, items)

    assert s3.get_object(Bucket=BUCKET, Key=victim.key)["Body"].read() == b"other"


def test_an_object_without_a_checksum_is_not_overwritten(dataset, s3):
    item = plan_upload(dataset)[0]
    s3.put_object(Bucket=BUCKET, Key=item.key, Body=b"manual upload")

    with pytest.raises(ValueError, match="never overwritten"):
        upload_items(s3, BUCKET, [item])


def test_dry_run_uploads_nothing(dataset, s3):
    result = upload_items(s3, BUCKET, plan_upload(dataset), dry_run=True)

    assert result["uploaded"]
    assert keys(s3) == []


def test_the_summary_is_uploaded_after_the_batch_files(dataset):
    order = []

    class Recorder:
        class exceptions:
            ClientError = type("ClientError", (Exception,), {})

        def head_object(self, **kwargs):
            error = self.exceptions.ClientError()
            error.response = {"Error": {"Code": "404"}}
            raise error

        def upload_file(self, path, bucket, key, ExtraArgs=None):
            order.append(key)

    upload_items(Recorder(), BUCKET, plan_upload(dataset))

    for batch in ("001", "002"):
        summary = order.index(f"runs/batch-{batch}.json")
        files = [i for i, k in enumerate(order) if k.endswith(f"batch-{batch}.jsonl")]

        assert files and max(files) < summary


# ------------------------------------- CLI ----------------------------------

def test_cli_uploads_and_reports(dataset, s3, capsys):
    assert upload_main(["--bucket", BUCKET, "--out", str(dataset)], client=s3) == 0
    first = capsys.readouterr().out

    assert "Uploaded" in first and "skipped 0" in first
    assert keys(s3)

    assert upload_main(["--bucket", BUCKET, "--out", str(dataset)], client=s3) == 0
    assert "Uploaded 0 files" in capsys.readouterr().out


def test_cli_dry_run_and_prefix(dataset, s3, capsys):
    assert upload_main(
        ["--bucket", BUCKET, "--out", str(dataset), "--prefix", "demo",
         "--dry-run"], client=s3,
    ) == 0

    out = capsys.readouterr().out

    assert "Would upload" in out
    assert f"s3://{BUCKET}/demo/historical/" in out
    assert keys(s3) == []


def test_cli_reports_errors_instead_of_crashing(dataset, s3, tmp_path, capsys):
    assert upload_main(["--bucket", BUCKET, "--out", str(tmp_path)], client=s3) == 1
    assert "error" in capsys.readouterr().out

    assert upload_main(
        ["--bucket", "no-such-bucket", "--out", str(dataset)], client=s3
    ) == 1
    assert "error" in capsys.readouterr().out


def test_sha256_helper_matches_hashlib(tmp_path):
    path = tmp_path / "f"
    path.write_bytes(b"abc" * 1_000_000)

    assert sha256_of(path) == hashlib.sha256(b"abc" * 1_000_000).hexdigest()
