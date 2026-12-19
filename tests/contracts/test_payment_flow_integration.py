
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.clearing.engine import clear_capture, clear_captures
from simulation.settlement.engine import settle_clearing, settle_clearings
from simulation.transactions.lifecycle import validate_transaction_lifecycle
from simulation.transactions.reconciliation import (
    reconcile_payment_lifecycle,
)


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "schemas" / "events" / "payment-event.schema.json"


@pytest.fixture
def transaction():
    return {
        "transaction_id": "txn-integration-001",
        "issuer_id": "iss-001",
        "amount_minor": 12550,
        "currency_code": "USD",
        "currency_exponent": 2,
        "is_cross_border": False,
        "transaction_status": "PENDING_AUTHORIZATION",
        "transaction_timestamp": "2026-12-19T10:00:00+00:00",
    }


@pytest.fixture
def validator():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def assert_events_match_schema(events, validator):
    for event in events:
        errors = list(validator.iter_errors(event))
        assert not errors, "\n".join(
            f"{error.json_path}: {error.message}"
            for error in errors
        )


def build_multi_capture_flow(transaction):
    """Execute a payment using two partial captures."""
    authorization = authorize_transaction(transaction)

    first_capture = capture_transaction(
        transaction,
        authorization,
        capture_amount_minor=5000,
    )

    second_capture = capture_transaction(
        transaction,
        authorization,
        capture_amount_minor=7550,
        previous_capture_events=[first_capture],
    )

    captures = [
        first_capture,
        second_capture,
    ]

    clearings = clear_captures(captures)
    settlements = settle_clearings(clearings)

    events = [
        authorization,
        *captures,
        *clearings,
        *settlements,
    ]

    return events


def test_complete_payment_flow(transaction, validator):
    authorization = authorize_transaction(transaction)

    capture = capture_transaction(
        transaction,
        authorization,
    )

    clearing = clear_capture(capture)

    settlement = settle_clearing(clearing)

    events = [
        authorization,
        capture,
        clearing,
        settlement,
    ]

    assert_events_match_schema(events, validator)

    validate_transaction_lifecycle(events)

    result = reconcile_payment_lifecycle(events)

    assert result["reconciled"] is True
    assert result["outcome"] == "SETTLED"
    assert result["event_count"] == 4
    assert result["transaction_id"] == transaction["transaction_id"]
    assert result["amount"] == "125.50"
    assert result["currency"] == "USD"


def test_payment_flow_handles_out_of_order_events(transaction):
    authorization = authorize_transaction(transaction)
    capture = capture_transaction(transaction, authorization)
    clearing = clear_capture(capture)
    settlement = settle_clearing(clearing)

    events = [
        settlement,
        capture,
        authorization,
        clearing,
    ]

    validate_transaction_lifecycle(events)

    result = reconcile_payment_lifecycle(events)

    assert result["reconciled"] is True
    assert result["outcome"] == "SETTLED"


def test_declined_payment_stops_after_authorization(
    transaction,
    validator,
):
    transaction["amount_minor"] = 6000000

    authorization = authorize_transaction(transaction)

    assert authorization["event_type"] == "AUTHORIZATION_DECLINED"

    assert_events_match_schema([authorization], validator)

    validate_transaction_lifecycle([authorization])

    result = reconcile_payment_lifecycle([authorization])

    assert result["reconciled"] is True
    assert result["outcome"] == "DECLINED"
    assert result["event_count"] == 1


def test_complete_multi_capture_payment_flow(transaction, validator):
    events = build_multi_capture_flow(transaction)

    # All generated events must conform to the canonical event schema.
    assert_events_match_schema(events, validator)

    # Validate lifecycle transitions and all cross-event references.
    validate_transaction_lifecycle(events)

    # Validate financial reconciliation.
    result = reconcile_payment_lifecycle(events)

    assert result["reconciled"] is True
    assert result["outcome"] == "SETTLED"
    assert result["event_count"] == 7
    assert result["transaction_id"] == transaction["transaction_id"]
    assert result["amount"] == "125.50"
    assert result["currency"] == "USD"

    assert [
        event["event_type"] for event in events
    ] == [
        "AUTHORIZATION_APPROVED",
        "CAPTURE_COMPLETED",
        "CAPTURE_COMPLETED",
        "CLEARING_ACCEPTED",
        "CLEARING_ACCEPTED",
        "SETTLEMENT_COMPLETED",
        "SETTLEMENT_COMPLETED",
    ]


def test_multi_capture_flow_handles_out_of_order_events(transaction):
    events = build_multi_capture_flow(transaction)

    shuffled_events = list(reversed(events))

    validate_transaction_lifecycle(shuffled_events)

    result = reconcile_payment_lifecycle(shuffled_events)

    assert result["reconciled"] is True
    assert result["outcome"] == "SETTLED"
    assert result["event_count"] == 7
