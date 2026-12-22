"""Write a run to disk.

Layout, inside ``<out>/batch-NNN/``:

    events.jsonl        every event, in time order (what Kafka will carry)
    transactions.jsonl  the purchase records the events were built from
    labels.jsonl        ground-truth fraud labels, kept apart from the events
    run_summary.json    settings, counts, rates and a checksum of events.jsonl

Output is deterministic: the same world and settings give the same bytes.
"""
import hashlib
import json
from datetime import timedelta
from pathlib import Path

from simulation.authentication.evaluation import summarize_authentication
from simulation.driver.config import RunConfig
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
        "authentication": summarize_authentication(
            result["decisions"], result["labels"]
        ),
        "fraud_detection": evaluate_detector(
            result["assessments"], result["labels"], "MEDIUM"
        ),
    }


def write_run(result: dict, config: RunConfig, out_dir) -> dict:
    """
    Validate and write one run. Nothing is written if validation fails.
    Returns the summary (also saved as ``run_summary.json``).
    """
    validation = validate_run(result["events"])

    directory = Path(out_dir) / f"batch-{config.batch:03d}"
    directory.mkdir(parents=True, exist_ok=True)

    checksum = _write(directory / "events.jsonl", result["events"])
    _write(directory / "transactions.jsonl", result["transactions"])
    _write(directory / "labels.jsonl", result["labels"])

    summary = build_summary(result, config, validation)
    summary["events_sha256"] = checksum

    (directory / "run_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    return summary
