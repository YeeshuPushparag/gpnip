"""Fetch the world from S3 so a new server continues the same dataset.

The world (customers, cards, merchants, terminals and the manifest of the
settings it was built with) is created once and then reused. S3 holds the
copy every batch was generated against, so a server with an empty disk loads
that copy instead of building a different one.

Nothing is left half-done: the files go to a temporary folder, are checked
against the SHA-256 the uploader stored on each object, and only then is the
folder renamed to ``world``.
"""
import shutil
from pathlib import Path

from simulation.upload.s3 import (
    MANIFEST,
    MANIFEST_KEY,
    WORLD_FILES,
    _key,
    _remote_sha,
    sha256_of,
    world_key,
)

PRESENT = "present"
DOWNLOADED = "downloaded"
ABSENT = "absent"
NO_MANIFEST = "no-manifest"


def fetch_world(client, bucket: str, out_dir, prefix: str = "") -> str:
    """Make ``<out_dir>/world`` exist if S3 has a world. Returns the outcome."""
    out_dir = Path(out_dir)
    world_dir = out_dir / "world"

    if (world_dir / MANIFEST).is_file():
        return PRESENT

    if world_dir.exists():
        raise ValueError(
            f"{world_dir} exists but has no {MANIFEST}. Remove it, or restore "
            "it, then run again."
        )

    manifest_key = _key(prefix, MANIFEST_KEY)

    if _remote_sha(client, bucket, manifest_key) is None:
        # World files uploaded before the manifest was uploaded too.
        if _remote_sha(client, bucket, _key(prefix, world_key("customers"))) is not None:
            return NO_MANIFEST

        return ABSENT

    wanted = {f"{name}.jsonl": _key(prefix, world_key(name)) for name in WORLD_FILES}
    wanted[MANIFEST] = manifest_key
    expected = {}

    for filename, key in wanted.items():
        remote = _remote_sha(client, bucket, key)

        if remote is None:
            raise ValueError(
                f"s3://{bucket}/{key} is missing: the world in S3 is incomplete."
            )

        if not remote:
            raise ValueError(
                f"s3://{bucket}/{key} has no stored checksum, so it cannot be "
                "verified."
            )

        expected[filename] = remote

    staging = out_dir / ".world-download"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)

    try:
        for filename, key in wanted.items():
            target = staging / filename
            client.download_file(bucket, key, str(target))

            if sha256_of(target) != expected[filename]:
                raise ValueError(
                    f"s3://{bucket}/{key} does not match its stored checksum."
                )

        staging.rename(world_dir)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return DOWNLOADED
