"""Pool files, on disk and in S3.

    pool/pool-NNNN.jsonl.gz   the cases, one per line, shuffled
    labels/batch-NNNN.jsonl   which payments are fraud, kept apart
    pool/pool-NNNN.json       counts and checksums; written last, so its
                              existence means the pool is complete

Databricks reads ``historical/`` and ``labels/``, never ``pool/``. A pool is
never overwritten: each one has the next number.
"""
import gzip
import io
import json
import re
from pathlib import Path

from simulation.pool.builder import FIRST_POOL
from simulation.upload.s3 import Item, sha256_of

SUMMARY_PATTERN = re.compile(r"^pool/pool-(\d+)\.json$")


def cases_key(number: int) -> str:
    return f"pool/pool-{number}.jsonl.gz"


def labels_key(number: int) -> str:
    return f"labels/batch-{number}.jsonl"


def summary_key(number: int) -> str:
    return f"pool/pool-{number}.json"


def _line(record: dict) -> str:
    return json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n"


def write_pool(pool: dict, out_dir) -> list[Item]:
    """Write one pool. Returns its files in upload order, the summary last."""
    out = Path(out_dir)
    number = pool["summary"]["number"]
    cases, labels, summary = (
        out / cases_key(number), out / labels_key(number),
        out / summary_key(number),
    )

    for path in (cases, labels):
        path.parent.mkdir(parents=True, exist_ok=True)

    # No file name or time in the gzip header: same pool, same bytes.
    with open(cases, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as packed:
            with io.TextIOWrapper(packed, encoding="utf-8", newline="\n") as text:
                text.writelines(_line(case) for case in pool["cases"])

    with open(labels, "w", encoding="utf-8", newline="\n") as handle:
        handle.writelines(_line(label) for label in pool["labels"])

    files = {
        cases_key(number): sha256_of(cases),
        labels_key(number): sha256_of(labels),
    }
    summary.write_text(
        json.dumps({**pool["summary"], "files": files},
                   indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    return [
        Item(path, key, sha256_of(path), path.stat().st_size)
        for path, key in (
            (labels, labels_key(number)),
            (cases, cases_key(number)),
            (summary, summary_key(number)),
        )
    ]


def read_cases(path):
    """The cases of a pool file, one at a time, without loading it whole."""
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            yield json.loads(line)


def next_pool(client, bucket: str) -> int:
    """One more than the highest complete pool in S3."""
    numbers = [FIRST_POOL - 1]

    for page in client.get_paginator("list_objects_v2").paginate(
            Bucket=bucket, Prefix="pool/"):
        for item in page.get("Contents", []):
            if match := SUMMARY_PATTERN.match(item["Key"]):
                numbers.append(int(match.group(1)))

    return max(numbers) + 1
