from copy import deepcopy

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.refunds.engine import create_refund
from simulation.transactions.lifecycle import validate_transaction_lifecycle
from simulation.transactions.reconciliation import (
    reconcile_payment_lifecycle,
)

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
def payment():
    transaction = {
        "transaction_id": "txn-refund-schema-001",
        "issuer_id": "iss-001",
        "amount_minor": 12550,
        "currency_code": "USD",
        "currency_exponent": 2,
        "is_cross_border": False,
        "transaction_status": "PENDING_AUTHORIZATION",
        "transaction_timestamp": "2026-12-19T10:00:00+00:00",
    }
    authorization = authorize_transaction(transaction)
    return [authorization, capture_transaction(transaction, authorization)]


def errors(validator, event):
    return list(validator.iter_errors(event))


# ----------------------------- schema ---------------------------------

def test_failed_refund_requires_failure_reason(payment, validator):
    failed = create_refund(payment, failure_reason="CARD_CLOSED")[1]

    assert not errors(validator, failed)

    del failed["payload"]["failure_reason"]
    assert errors(validator, failed)


def test_failure_reason_is_rejected_on_non_failed_refunds(payment, validator):
    requested, completed = create_refund(payment)

    for event in (requested, completed):
        event["payload"]["failure_reason"] = "CARD_CLOSED"
        assert errors(validator, event)


def test_unknown_failure_reason_is_rejected(payment, validator):
    failed = create_refund(payment, failure_reason="CARD_CLOSED")[1]
    failed["payload"]["failure_reason"] = "BECAUSE"

    assert errors(validator, failed)


def test_refund_events_require_schema_version_1_1(payment, validator):
    requested = create_refund(payment)[0]
    requested["schema_version"] = "1.0"

    assert errors(validator, requested)


def test_refund_payload_rejects_unknown_fields(payment, validator):
    requested = create_refund(payment)[0]
    requested["payload"]["note"] = "extra"

    assert errors(validator, requested)


def test_refund_status_must_match_event_type(payment, validator):
    requested = create_refund(payment)[0]
    requested["payload"]["refund_status"] = "COMPLETED"

    assert errors(validator, requested)


def test_refund_amount_must_be_a_decimal_string(payment, validator):
    requested = create_refund(payment)[0]
    requested["payload"]["refund_amount"] = 50.0

    assert errors(validator, requested)


def test_existing_payment_events_are_still_valid(payment, validator):
    for event in payment:
        assert not errors(validator, event)
        assert event["schema_version"] == "1.0"


# ---------------------------- lifecycle -------------------------------

def test_refund_alone_is_a_valid_lifecycle(payment):
    validate_transaction_lifecycle(create_refund(payment))


def test_requested_only_refund_is_a_valid_pending_lifecycle(payment):
    validate_transaction_lifecycle(create_refund(payment)[:1])


def test_refund_outcome_without_request_is_rejected(payment):
    outcome_only = create_refund(payment)[1:]

    with pytest.raises(ValueError, match="Invalid refund lifecycle"):
        validate_transaction_lifecycle(outcome_only)


def test_refund_cannot_have_two_outcomes(payment):
    requested, completed = create_refund(payment)
    failed = deepcopy(completed)
    failed["event_type"] = "REFUND_FAILED"
    failed["event_sequence"] = 3

    with pytest.raises(ValueError, match="Invalid refund lifecycle"):
        validate_transaction_lifecycle([requested, completed, failed])


def test_refund_sequences_must_be_contiguous(payment):
    requested, completed = create_refund(payment)
    completed["event_sequence"] = 5

    with pytest.raises(ValueError, match="contiguous"):
        validate_transaction_lifecycle([requested, completed])


def test_refund_status_must_match_its_event_type(payment):
    requested, completed = create_refund(payment)
    completed["payload"]["refund_status"] = "FAILED"

    with pytest.raises(ValueError, match="does not match event type"):
        validate_transaction_lifecycle([requested, completed])


def test_refund_cannot_reference_itself(payment):
    events = create_refund(payment)

    for event in events:
        event["payload"]["original_transaction_id"] = event["transaction_id"]

    with pytest.raises(ValueError, match="cannot reference itself"):
        validate_transaction_lifecycle(events)


def test_refund_requires_original_transaction_id(payment):
    events = create_refund(payment)
    del events[0]["payload"]["original_transaction_id"]

    with pytest.raises(ValueError, match="Missing original transaction"):
        validate_transaction_lifecycle(events)


def test_refund_events_must_share_one_refund_id(payment):
    events = create_refund(payment)
    events[1]["payload"]["refund_id"] = "rfd-other"

    with pytest.raises(ValueError, match="share one refund_id"):
        validate_transaction_lifecycle(events)


def test_refund_events_cannot_join_a_payment_lifecycle(payment):
    refund = create_refund(payment)[0]
    refund["transaction_id"] = payment[0]["transaction_id"]
    refund["event_sequence"] = 3

    with pytest.raises(ValueError, match="cannot be part of a payment"):
        validate_transaction_lifecycle([*payment, refund])


def test_payment_reconciliation_does_not_accept_refund_events(payment):
    with pytest.raises(ValueError, match="Invalid payment lifecycle"):
        reconcile_payment_lifecycle(create_refund(payment))
