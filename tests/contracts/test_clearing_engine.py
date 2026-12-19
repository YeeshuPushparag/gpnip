
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from simulation.clearing.engine import clear_capture


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "schemas" / "events" / "payment-event.schema.json"


@pytest.fixture
def capture_event():
    return {
        "event_id": "capture-event-001",
        "transaction_id": "txn-clearing-001",
        "correlation_id": "corr-txn-clearing-001",
        "event_type": "CAPTURE_COMPLETED",
        "event_timestamp": "2026-12-01T10:00:00.002000+00:00",
        "event_sequence": 2,
        "schema_version": "1.0",
        "source_system": "capture_service",
        "payload": {
            "capture_id": "capture-txn-clearing-001",
            "authorization_id": "auth-txn-clearing-001",
            "capture_amount": "125.50",
            "currency_code": "USD",
            "capture_status": "COMPLETED",
        },
    }


def test_completed_capture_is_accepted_for_clearing(capture_event):
    event = clear_capture(capture_event)

    assert event["event_type"] == "CLEARING_ACCEPTED"
    assert event["transaction_id"] == capture_event["transaction_id"]
    assert event["event_sequence"] == 3
    assert event["payload"]["capture_id"] == "capture-txn-clearing-001"
    assert event["payload"]["clearing_amount"] == "125.50"
    assert event["payload"]["currency_code"] == "USD"
    assert event["payload"]["clearing_status"] == "ACCEPTED"


def test_clearing_event_matches_schema(capture_event):
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)

    event = clear_capture(capture_event)

    errors = list(validator.iter_errors(event))
    assert not errors, "\n".join(error.message for error in errors)


def test_non_capture_event_is_rejected(capture_event):
    capture_event["event_type"] = "AUTHORIZATION_APPROVED"

    with pytest.raises(ValueError, match="Only completed captures"):
        clear_capture(capture_event)


def test_incomplete_capture_is_rejected(capture_event):
    capture_event["payload"]["capture_status"] = "PENDING"

    with pytest.raises(ValueError, match="must be COMPLETED"):
        clear_capture(capture_event)


def test_invalid_capture_amount_is_rejected(capture_event):
    capture_event["payload"]["capture_amount"] = "-10.00"

    with pytest.raises(ValueError, match="must be positive"):
        clear_capture(capture_event)


def test_invalid_currency_is_rejected(capture_event):
    capture_event["payload"]["currency_code"] = "US"

    with pytest.raises(ValueError, match="Invalid currency_code"):
        clear_capture(capture_event)


def test_clearing_event_is_deterministic(capture_event):
    first = clear_capture(capture_event)
    second = clear_capture(capture_event)

    assert first == second
