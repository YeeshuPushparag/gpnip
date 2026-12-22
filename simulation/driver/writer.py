"""Write a run to disk.

Layout, inside the output folder (it mirrors the S3 layout of the project
specification, so uploading is a plain sync of ``historical/``):

    historical/<domain>/batch-NNN.jsonl   one folder per domain (see domains.py);
                                          events in time order. Empty domains
                                          get no file.
    labels/batch-NNN.jsonl                ground-truth fraud labels, kept apart
    runs/batch-NNN.json                   settings, counts, rates and a checksum
                                          per file; written last, so its
                                          existence means the batch is complete

Output is deterministic: the same world and settings give the same bytes.
"""
import hashlib
import json
from datetime import timedelta
from pathlib import Path

from simulation.authentication.evaluation import summarize_authentication
from simulation.driver.config import RunConfig
from simulation.driver.domains import DOMAINS, domain_of
from simulation.driver.validation import validate_run
from simulation.fraud.evaluation import evaluate_detector


def _line(record: dict) -> str:
    return json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n"


def _write(path: Path, records: list[dict]) -> str:
    digest = hashlib.sha256()

    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            line = _line(record)
            handle.write(line)
            digest.update(line.encode("utf-8"))

    return digest.hexdigest()


def _plain(value):
    """Turn settings (timedeltas, datetimes, tuples) into JSON values."""
    if isinstance(value, timedelta):
        return value.total_seconds()

    if hasattr(value, "isoformat"):
        return value.isoformat()

    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}

    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]

    return value


def _settings(config: RunConfig) -> dict:
    return _plain({
        "transactions": config.transactions,
        "seed": config.seed,
        "batch": config.batch,
        "as_of": config.as_of,
        "fraud_rate": config.fraud_rate,
        "uncaptured_probability": config.uncaptured_probability,
        "partial_capture_probability": config.partial_capture_probability,
        "fraud": config.fraud.to_dict(),
        "authentication": config.authentication.to_dict(),
        "timing": {
            name: getattr(config.timing, name)
            for name in config.timing.__dataclass_fields__
        },
    })


def build_summary(result: dict, config: RunConfig, validation: dict) -> dict:
    event_counts: dict[str, int] = {}

    for event in result["events"]:
        event_counts[event["event_type"]] = (
            event_counts.get(event["event_type"], 0) + 1
        )

    return {
        "settings": _settings(config),
        "validation": validation,
        "event_counts": dict(sorted(event_counts.items())),
        "transaction_records": len(result["transactions"]),
        "authentication": summarize_authentication(
            result["decisions"], result["labels"]
        ),
        "fraud_detection": evaluate_detector(
            result["assessments"], result["labels"], "MEDIUM"
        ),
    }


def write_run(
    result: dict,
    config: RunConfig,
    out_dir,
    schema_sample_rate: float = 1.0,
) -> dict:
    """
    Validate and write one run. Nothing is written if validation fails.
    Returns the summary (also saved as ``runs/batch-NNN.json``).

    schema_sample_rate: see ``validate_run``.
    """
    validation = validate_run(result["events"], schema_sample_rate)

    out = Path(out_dir)
    name = f"batch-{config.batch:03d}.jsonl"

    by_domain: dict[str, list[dict]] = {domain: [] for domain in DOMAINS}
    by_domain["transactions"] = result["transactions"]

    for event in result["events"]:
        by_domain[domain_of(event["event_type"])].append(event)

    files = {}

    for domain in DOMAINS:
        records = by_domain[domain]

        if not records:
            continue

        path = out / "historical" / domain / name
        path.parent.mkdir(parents=True, exist_ok=True)

        files[f"historical/{domain}/{name}"] = {
            "records": len(records),
            "sha256": _write(path, records),
        }

    labels_path = out / "labels" / name
    labels_path.parent.mkdir(parents=True, exist_ok=True)

    files[f"labels/{name}"] = {
        "records": len(result["labels"]),
        "sha256": _write(labels_path, result["labels"]),
    }

    summary = build_summary(result, config, validation)
    summary["files"] = files

    run_path = out / "runs" / f"batch-{config.batch:03d}.json"
    run_path.parent.mkdir(parents=True, exist_ok=True)
    run_path.write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    return summary
