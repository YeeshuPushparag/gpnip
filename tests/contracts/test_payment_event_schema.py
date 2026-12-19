
import json
from copy import deepcopy
from pathlib import Path

import pytest
from jsonschema import (
    Draft202012Validator,
    FormatChecker,
    ValidationError,
)


ROOT = Path(__file__).resolve().parents[2]

SCHEMA_PATH = ROOT / "schemas/events/payment-event.schema.json"
EXAMPLES_PATH = ROOT / "schemas/events/payment-events.example.json"


def load_json(path: Path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def create_validator():
    schema = load_json(SCHEMA_PATH)

    return Draft202012Validator(
        schema,
        format_checker=FormatChecker()
    )


def test_payment_events_match_schema():
    events = load_json(EXAMPLES_PATH)
    validator = create_validator()

    errors = [
        (index, error)
        for index, event in enumerate(events)
        for error in validator.iter_errors(event)
    ]

    assert not errors, "\n".join(
        f"Event index: {index} | "
        f"Path: {list(error.absolute_path)} | {error.message}"
        for index, error in errors
    )

def test_event_ids_are_unique():
    events = load_json(EXAMPLES_PATH)

    event_ids = [event["event_id"] for event in events]

    assert len(event_ids) == len(set(event_ids))


def test_event_sequences_are_unique_per_transaction():
    events = load_json(EXAMPLES_PATH)

    sequences = [
        (event["transaction_id"], event["event_sequence"])
        for event in events
    ]

    assert len(sequences) == len(set(sequences))


def test_declined_authorization_cannot_be_approved():
    events = load_json(EXAMPLES_PATH)
    validator = create_validator()

    declined_event = next(
        event
        for event in events
        if event["event_type"] == "AUTHORIZATION_DECLINED"
    )

    invalid_event = deepcopy(declined_event)
    invalid_event["payload"]["authorization_status"] = "APPROVED"

    with pytest.raises(ValidationError):
        validator.validate([invalid_event])
