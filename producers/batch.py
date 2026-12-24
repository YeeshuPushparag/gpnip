"""Read one batch from S3, ready to publish.

Only the event files are ever requested. The fraud labels (``labels/``) and the
purchase records (``historical/transactions``) are not events and are never read
here, so they cannot end up in Kafka by mistake.
"""
import heapq
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from simulation.driver.domains import EVENT_DOMAINS, domain_of, topic_of
from simulation.upload.s3 import _key, sha256_of


@dataclass(frozen=True)
class Event:
    topic: str
    key: str           # transaction_id
    value: bytes       # the line exactly as it is in S3
    event_id: str
    event_type: str
    timestamp: datetime


@dataclass(frozen=True)
class Batch:
    number: int
    counts: dict       # topic -> number of events, for the topics in this batch
    paths: dict        # domain -> local file

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def fetch_batch(client, bucket: str, number: int, folder, prefix: str = "") -> Batch:
    """Download the event files of one complete batch and check their checksums."""
    name = f"batch-{number:03d}"
    summary_key = _key(prefix, f"runs/{name}.json")

    try:
        body = client.get_object(Bucket=bucket, Key=summary_key)["Body"].read()
    except client.exceptions.ClientError as error:
        if error.response["Error"]["Code"] in ("NoSuchKey", "404"):
            raise ValueError(
                f"Batch {number} is not in s3://{bucket} (no {summary_key}). "
                "Generate and upload it first."
            ) from None

        raise

    files = json.loads(body)["files"]
    counts, paths = {}, {}

    for domain in EVENT_DOMAINS:
        relative = f"historical/{domain}/{name}.jsonl"

        if relative not in files:  # a domain with no events in this batch
            continue

        path = Path(folder) / f"{domain}.jsonl"
        client.download_file(bucket, _key(prefix, relative), str(path))

        if sha256_of(path) != files[relative]["sha256"]:
            raise ValueError(f"{relative} does not match the checksum in {summary_key}.")

        counts[topic_of(domain)] = files[relative]["records"]
        paths[domain] = path

    if not paths:
        raise ValueError(f"Batch {number} has no events.")

    return Batch(number, counts, paths)


def _read(domain: str, path: Path):
    topic = topic_of(domain)

    with open(path, "rb") as handle:
        for line in handle:
            value = line.rstrip(b"\n")
            record = json.loads(value)

            if domain_of(record["event_type"]) != domain:
                raise ValueError(f"{record['event_type']} does not belong in {path.name}.")

            yield Event(
                topic=topic,
                key=record["transaction_id"],
                value=value,
                event_id=record["event_id"],
                event_type=record["event_type"],
                timestamp=datetime.fromisoformat(record["event_timestamp"]),
            )


def events_in_time_order(batch: Batch):
    """Every event of the batch, oldest first.

    Each file is already in time order, so they are merged line by line; the
    batch is never held in memory as a whole.
    """
    streams = [_read(domain, path) for domain, path in batch.paths.items()]

    return heapq.merge(*streams, key=lambda event: event.timestamp)
