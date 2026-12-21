import json
from decimal import Decimal
from copy import deepcopy
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.refunds.engine import create_refund
from simulation.reversals.engine import create_reversal
from simulation.transactions.common import (
    format_amount,
    parse_amount,
    validate_probability,
)
from simulation.transactions.event_types import (
    ALLOWED_EVENT_TYPES,
    REVERSAL_TYPES,
)
from simulation.transactions.lifecycle import validate_transaction_lifecycle
from simulation.transactions.payment_summary import summarize_payment
from simulation.transactions.reconciliation import reconcile_payment_lifecycle

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "schemas" / "events" / "payment-event.schema.json"
)


@pytest.fixture
def validator():
    return Draft202012Validator(
        json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    )


@pytest.fixture
def transaction():
    return {
        "transaction_id": "txn-reversal-schema-001",
        "issuer_id": "iss-001",
        "amount_minor": 12550,
        "currency_code": "USD",
        "currency_exponent": 2,
        "is_cross_border": False,
        "transaction_status": "PENDING_AUTHORIZATION",
        "transaction_timestamp": "2026-12-19T10:00:00+00:00",
    }


@pytest.fixture
def authorization(transaction):
    return authorize_transaction(transaction)


def errors(validator, event):
    return list(validator.iter_errors(event))


def test_reversal_event_types_are_registered():
    assert REVERSAL_TYPES == {"REVERSAL_REQUESTED", "REVERSAL_COMPLETED"}
    assert REVERSAL_TYPES <= ALLOWED_EVENT_TYPES


def test_reversal_requires_a_reason(authorization, validator):
    event = create_reversal([authorization])[0]
    assert not errors(validator, event)

    del event["payload"]["reversal_reason"]
    assert errors(validator, event)


def test_reversal_reason_must_be_known(authorization, validator):
    event = create_reversal([authorization])[0]
    event["payload"]["reversal_reason"] = "BECAUSE"

    assert errors(validator, event)


def test_reversal_requires_schema_version_1_1(authorization, validator):
    event = create_reversal([authorization])[0]
    event["schema_version"] = "1.0"

    assert errors(validator, event)


def test_reversal_payload_rejects_extra_fields(authorization, validator):
    event = create_reversal([authorization])[0]
    event["payload"]["notes"] = "extra"

    assert errors(validator, event)


def test_reversal_status_must_match_the_schema_enum(authorization, validator):
    event = create_reversal([authorization])[1]
    event["payload"]["reversal_status"] = "FAILED"

    assert errors(validator, event)


def test_payment_lifecycle_rejects_reversal_and_refund_events(
    transaction, authorization
):
    capture = capture_transaction(transaction, authorization)
    reversal = create_reversal([authorization], 5000)
    refund = create_refund([authorization, capture], 1000)

    for linked in (reversal, refund):
        events = deepcopy(linked)
        for index, event in enumerate(events):
            event["transaction_id"] = authorization["transaction_id"]
            event["event_sequence"] = 10 + index

        with pytest.raises(ValueError, match="cannot be part of a payment"):
            validate_transaction_lifecycle([authorization, capture, *events])


def test_reversal_transaction_rejects_mixed_transaction_ids(authorization):
    events = create_reversal([authorization])
    events[1]["transaction_id"] = "reversal-other-001"

    with pytest.raises(ValueError):
        validate_transaction_lifecycle(events)


def test_standalone_reversal_lifecycle_is_valid(authorization):
    validate_transaction_lifecycle(create_reversal([authorization]))
    validate_transaction_lifecycle(create_reversal([authorization])[:1])


def test_reversal_must_start_with_requested(authorization):
    events = create_reversal([authorization])

    with pytest.raises(ValueError):
        validate_transaction_lifecycle(events[1:])


def test_reconcile_payment_lifecycle_does_not_accept_reversal_events(
    authorization,
):
    reversal = create_reversal([authorization])

    with pytest.raises(ValueError):
        reconcile_payment_lifecycle([authorization, *reversal])


# ---------------------- shared helpers --------------------------------

def test_summarize_payment_without_capture(authorization):
    summary = summarize_payment([authorization])

    assert summary["authorized"] == Decimal("125.50")
    assert summary["captured"] == 0
    assert summary["currency"] == "USD"
    assert summary["exponent"] == 2
    assert summary["authorization_id"] == "auth-txn-reversal-schema-001"
    assert summary["last_timestamp"] == summary["authorization_timestamp"]


def test_summarize_payment_with_captures(transaction, authorization):
    first = capture_transaction(
        transaction, authorization, capture_amount_minor=5000
    )
    summary = summarize_payment([authorization, first])

    assert summary["captured"] == Decimal("50.00")
    assert summary["first_capture_timestamp"] == summary["last_capture_timestamp"]


def test_summarize_payment_rejects_declined_and_empty(transaction):
    transaction["amount_minor"] = 6_000_000
    declined = authorize_transaction(transaction)

    with pytest.raises(ValueError, match="Only approved"):
        summarize_payment([declined])

    with pytest.raises(ValueError):
        summarize_payment([])


def test_summarize_payment_rejects_over_capture(transaction, authorization):
    capture = capture_transaction(transaction, authorization)
    capture["payload"]["capture_amount"] = "999.99"

    with pytest.raises(ValueError, match="exceeds the authorized"):
        summarize_payment([authorization, capture])


def test_amount_helpers_round_trip():
    assert parse_amount("125.50", "amount") == Decimal("125.50")
    assert format_amount(Decimal("125.5"), 2) == "125.50"
    assert format_amount(Decimal("500"), 0) == "500"


@pytest.mark.parametrize("value", [0, 1, 0.5, 1.0])
def test_validate_probability_accepts_bounds(value):
    validate_probability("p", value)


@pytest.mark.parametrize("value", [-0.01, 1.01, "0.5", True, None])
def test_validate_probability_rejects_invalid(value):
    with pytest.raises(ValueError, match="p must be between 0 and 1"):
        validate_probability("p", value)
