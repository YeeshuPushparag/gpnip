
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from simulation.settlement.engine import settle_clearing


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "schemas" / "events" / "payment-event.schema.json"


@pytest.fixture
def clearing_event():
    return {
        "event_id": "clearing-event-001",
        "transaction_id": "txn-settlement-001",
        "correlation_id": "corr-txn-settlement-001",
        "event_type": "CLEARING_ACCEPTED",
        "event_timestamp": "2026-12-01T10:00:00.003000+00:00",
        "event_sequence": 3,
        "schema_version": "1.0",
        "source_system": "clearing_service",
        "payload": {
            "clearing_id": "clearing-txn-settlement-001",
            "capture_id": "capture-txn-settlement-001",
            "clearing_amount": "125.50",
            "currency_code": "USD",
            "clearing_status": "ACCEPTED",
        },
    }


def test_accepted_clearing_is_settled(clearing_event):
    event = settle_clearing(clearing_event)

    assert event["event_type"] == "SETTLEMENT_COMPLETED"
    assert event["transaction_id"] == clearing_event["transaction_id"]
    assert event["event_sequence"] == 4
    assert event["payload"]["clearing_id"] == "clearing-txn-settlement-001"
    assert event["payload"]["settlement_amount"] == "125.50"
    assert event["payload"]["settlement_currency"] == "USD"
    assert event["payload"]["settlement_status"] == "COMPLETED"


def test_settlement_event_matches_schema(clearing_event):
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)

    event = settle_clearing(clearing_event)

    errors = list(validator.iter_errors(event))
    assert not errors, "\n".join(error.message for error in errors)


def test_non_clearing_event_is_rejected(clearing_event):
    clearing_event["event_type"] = "CAPTURE_COMPLETED"

    with pytest.raises(ValueError, match="Only accepted clearing"):
        settle_clearing(clearing_event)


def test_unaccepted_clearing_is_rejected(clearing_event):
    clearing_event["payload"]["clearing_status"] = "PENDING"

    with pytest.raises(ValueError, match="must be ACCEPTED"):
        settle_clearing(clearing_event)


def test_invalid_clearing_amount_is_rejected(clearing_event):
    clearing_event["payload"]["clearing_amount"] = "-10.00"

    with pytest.raises(ValueError, match="must be positive"):
        settle_clearing(clearing_event)


def test_invalid_currency_is_rejected(clearing_event):
    clearing_event["payload"]["currency_code"] = "US"

    with pytest.raises(ValueError, match="Invalid currency_code"):
        settle_clearing(clearing_event)


def test_settlement_event_is_deterministic(clearing_event):
    first = settle_clearing(clearing_event)
    second = settle_clearing(clearing_event)

    assert first == second
