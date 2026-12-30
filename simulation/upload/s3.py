"""Upload a dataset folder to S3, keeping the layout of the project spec.

    s3://<bucket>/[prefix/]historical/<domain>/batch-NNN.jsonl
    s3://<bucket>/[prefix/]historical/{customers,cards,merchants,terminals}/<name>.jsonl
    s3://<bucket>/[prefix/]world/manifest.json     (settings the world was built with)
    s3://<bucket>/[prefix/]labels/batch-NNN.jsonl
    s3://<bucket>/[prefix/]runs/batch-NNN.json

Rules:
  * Only complete batches are uploaded (the ``runs/`` summary exists).
  * Every file is checked against its SHA-256 before upload: the summary's
    checksum for batch files, a fresh one for world files.
  * Each object carries its SHA-256 as metadata. A file already in S3 with the
    same checksum is skipped, so the command can be repeated safely. A file in
    S3 with a *different* checksum is an error: batches are never overwritten.
  * Within a batch the summary goes last, so its presence in S3 means the
    batch is complete there too.
  * ``labels/`` sits outside ``historical/`` so an Auto Loader on
    ``historical/`` never ingests ground truth.
"""
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

WORLD_FILES = ("customers", "cards", "merchants", "terminals")
MANIFEST = "manifest.json"
MANIFEST_KEY = "world/manifest.json"
BATCH_PATTERN = re.compile(r"^batch-(\d{3,6})\.json$")


@dataclass(frozen=True)
class Item:
    path: Path
    key: str
    sha256: str
    size: int


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()

    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def _key(prefix: str, relative: str) -> str:
    prefix = prefix.strip("/")

    return f"{prefix}/{relative}" if prefix else relative


def completed_batches(out_dir) -> list[int]:
    runs = Path(out_dir) / "runs"

    if not runs.is_dir():
        return []

    found = []

    for path in runs.iterdir():
        match = BATCH_PATTERN.match(path.name)

        if match:
            found.append(int(match.group(1)))

    return sorted(found)


def world_key(name: str) -> str:
    return f"historical/{name}/{name}.jsonl"


def plan_world(out_dir, prefix: str = "") -> list[Item]:
    """The world files, then the manifest that says how the world was built."""
    world = Path(out_dir) / "world"
    items = []

    for name in WORLD_FILES:
        path = world / f"{name}.jsonl"

        if not path.is_file():
            raise ValueError(f"World file is missing: {path}")

        items.append(
            Item(path, _key(prefix, world_key(name)),
                 sha256_of(path), path.stat().st_size)
        )

    manifest = world / MANIFEST

    if not manifest.is_file():
        raise ValueError(f"World file is missing: {manifest}")

    items.append(
        Item(manifest, _key(prefix, MANIFEST_KEY),
             sha256_of(manifest), manifest.stat().st_size)
    )

    return items


def plan_batch(out_dir, batch: int, prefix: str = "") -> list[Item]:
    """Files of one complete batch, summary last."""
    out_dir = Path(out_dir)
    name = f"batch-{batch:03d}"
    summary_path = out_dir / "runs" / f"{name}.json"

    if not summary_path.is_file():
        raise ValueError(
            f"Batch {batch} is not complete (no {summary_path.name} in runs/)."
        )

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    items = []

    for relative, info in sorted(summary["files"].items()):
        path = out_dir / relative

        if not path.is_file():
            raise ValueError(f"Batch {batch} file is missing: {relative}")

        actual = sha256_of(path)

        if actual != info["sha256"]:
            raise ValueError(
                f"{relative} does not match the checksum in {summary_path.name}; "
                "it was changed after the run."
            )

        items.append(
            Item(path, _key(prefix, relative), actual, path.stat().st_size)
        )

    items.append(
        Item(summary_path, _key(prefix, f"runs/{name}.json"),
             sha256_of(summary_path), summary_path.stat().st_size)
    )

    return items


def plan_upload(out_dir, prefix: str = "", batches=None,
                include_world: bool = True) -> list[Item]:
    available = completed_batches(out_dir)
    chosen = available if batches is None else sorted(set(batches))

    missing = [b for b in chosen if b not in available]

    if missing:
        raise ValueError(f"Batch {missing[0]} is not complete or does not exist.")

    items = plan_world(out_dir, prefix) if include_world else []

    for batch in chosen:
        items.extend(plan_batch(out_dir, batch, prefix))

    return items


def _remote_sha(client, bucket: str, key: str):
    """SHA-256 stored on the object, ``None`` if absent, ``""`` if untagged."""
    try:
        head = client.head_object(Bucket=bucket, Key=key)
    except client.exceptions.ClientError as error:
        if error.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return None

        raise

    return head.get("Metadata", {}).get("sha256", "")


def upload_items(client, bucket: str, items: list[Item],
                 dry_run: bool = False) -> dict:
    """Upload ``items`` in order. Returns counts and the keys of each outcome."""
    result = {"uploaded": [], "skipped": [], "bytes": 0}

    for item in items:
        remote = _remote_sha(client, bucket, item.key)

        if remote == item.sha256:
            result["skipped"].append(item.key)
            continue

        if remote is not None:
            raise ValueError(
                f"s3://{bucket}/{item.key} already exists with different "
                "content. Batches are never overwritten; use a new batch number "
                "or a different prefix."
            )

        if not dry_run:
            client.upload_file(
                str(item.path), bucket, item.key,
                ExtraArgs={
                    "Metadata": {"sha256": item.sha256},
                    "ServerSideEncryption": "AES256",
                    "ContentType": "application/json",
                },
            )

        result["uploaded"].append(item.key)
        result["bytes"] += item.size

    return result
