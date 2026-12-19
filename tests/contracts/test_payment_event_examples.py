
import json
from pathlib import Path

import pytest
from jsonschema.validators import validator_for


ROOT = Path(__file__).resolve().parents[2]

SCHEMA_PATH = ROOT / "schemas" / "events" / "payment-event.schema.json"
EXAMPLES_PATH = ROOT / "schemas" / "events" / "payment-events.example.json"

EXPECTED_EVENT_TYPES = {
    "AUTHORIZATION_APPROVED",
    "AUTHORIZATION_DECLINED",
    "CAPTURE_COMPLETED",
    "CLEARING_ACCEPTED",
    "SETTLEMENT_COMPLETED",
}


@pytest.fixture(scope="module")
def event_schema():
    with SCHEMA_PATH.open(encoding="utf-8") as file:
        schema = json.load(file)

    validator_class = validator_for(schema)
    validator_class.check_schema(schema)

    return schema


@pytest.fixture(scope="module")
def example_events():
    with EXAMPLES_PATH.open(encoding="utf-8") as file:
        examples = json.load(file)

    if isinstance(examples, dict):
        examples = examples.get("events")

    if not isinstance(examples, list):
        pytest.fail(
            "payment-events.example.json must contain "
            "a JSON array or an object with an 'events' array."
        )

    if not examples:
        pytest.fail("payment-events.example.json contains no events.")

    return examples


def test_example_events_match_schema(event_schema, example_events):
    validator = validator_for(event_schema)(event_schema)

    errors = []

    for index, event in enumerate(example_events):
        for error in validator.iter_errors(event):
            errors.append(
                f"Example event at index {index}: "
                f"{error.message}"
            )

    assert not errors, "\n".join(errors)


def test_example_events_cover_all_supported_event_types(example_events):
    actual_event_types = {
        event.get("event_type")
        for event in example_events
        if isinstance(event, dict)
    }

    missing = EXPECTED_EVENT_TYPES - actual_event_types

    assert not missing, (
        f"Missing example events for: {sorted(missing)}"
    )


def test_example_event_ids_are_unique(example_events):
    event_ids = [
        event.get("event_id")
        for event in example_events
        if isinstance(event, dict)
    ]

    assert len(event_ids) == len(set(event_ids)), (
        "Example events contain duplicate event_id values."
    )
