import json
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.clearing.engine import clear_capture
from simulation.refunds.engine import (
    create_refund,
    get_refundable_amount_minor,
    reconcile_refunds,
)
from simulation.settlement.engine import settle_clearing
from simulation.transactions.lifecycle import validate_transaction_lifecycle

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "schemas" / "events" / "payment-event.schema.json"
)


@pytest.fixture
def transaction():
    return {
        "transaction_id": "txn-refund-001",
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
    return Draft202012Validator(
        json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    )


@pytest.fixture
def payment(transaction):
    """A fully settled payment: authorization, capture, clearing, settlement."""
    authorization = authorize_transaction(transaction)
    capture = capture_transaction(transaction, authorization)
    clearing = clear_capture(capture)
    settlement = settle_clearing(clearing)
    return [authorization, capture, clearing, settlement]


def ts(event):
    return datetime.fromisoformat(event["event_timestamp"])


def test_full_refund_has_own_transaction_and_shared_correlation(payment):
    events = create_refund(payment)

    requested, completed = events

    assert [e["event_type"] for e in events] == [
        "REFUND_REQUESTED",
        "REFUND_COMPLETED",
    ]
    assert [e["event_sequence"] for e in events] == [1, 2]

    for event in events:
        assert event["transaction_id"] == "refund-txn-refund-001-001"
        assert event["transaction_id"] != payment[0]["transaction_id"]
        assert event["correlation_id"] == payment[0]["correlation_id"]
        assert event["schema_version"] == "1.1"
        assert event["source_system"] == "refund_service"
        assert event["payload"]["original_transaction_id"] == "txn-refund-001"
        assert event["payload"]["refund_amount"] == "125.50"
        assert event["payload"]["currency_code"] == "USD"

    assert requested["payload"]["refund_status"] == "REQUESTED"
    assert completed["payload"]["refund_status"] == "COMPLETED"
    assert ts(requested) > ts(payment[-1])
    assert ts(completed) > ts(requested)


def test_refund_events_match_schema(payment, validator):
    completed = create_refund(payment)
    failed = create_refund(payment, failure_reason="CARD_CLOSED")

    for event in [*completed, *failed]:
        errors = list(validator.iter_errors(event))
        assert not errors, "\n".join(e.message for e in errors)


def test_refund_is_reproducible(payment):
    assert create_refund(payment, 5000) == create_refund(payment, 5000)


def test_event_ids_are_unique_across_refunds(payment):
    first = create_refund(payment, 5000)
    second = create_refund(payment, 5000, previous_refund_events=first)

    ids = [e["event_id"] for e in first + second]
    assert len(ids) == len(set(ids))


def test_partial_refunds_accumulate_to_captured_amount(payment):
    first = create_refund(payment, 5000)
    assert get_refundable_amount_minor(payment, first) == 7550

    second = create_refund(payment, 7550, previous_refund_events=first)
    assert get_refundable_amount_minor(payment, first + second) == 0

    assert second[0]["transaction_id"] == "refund-txn-refund-001-002"
    assert second[0]["payload"]["refund_id"] == "rfd-txn-refund-001-002"
    assert ts(second[0]) > ts(first[-1])

    result = reconcile_refunds(payment, first + second)

    assert result["captured_amount"] == "125.50"
    assert result["refunded_amount"] == "125.50"
    assert result["remaining_refundable"] == "0.00"
    assert result["refund_count"] == 2
    assert result["fully_refunded"] is True
    assert result["reconciled"] is True


def test_refunds_cannot_exceed_captured_amount(payment):
    first = create_refund(payment, 10000)

    with pytest.raises(ValueError, match="exceeds the refundable"):
        create_refund(payment, 2551, previous_refund_events=first)

    with pytest.raises(ValueError, match="exceeds the refundable"):
        create_refund(payment, 12551)


def test_fully_refunded_payment_cannot_be_refunded_again(payment):
    first = create_refund(payment)

    with pytest.raises(ValueError, match="no refundable amount"):
        create_refund(payment, previous_refund_events=first)


def test_default_amount_is_whatever_remains(payment):
    first = create_refund(payment, 5000)
    second = create_refund(payment, previous_refund_events=first)

    assert second[0]["payload"]["refund_amount"] == "75.50"


def test_failed_refund_does_not_use_refundable_amount(payment):
    failed = create_refund(payment, failure_reason="ISSUER_UNAVAILABLE")

    assert failed[1]["event_type"] == "REFUND_FAILED"
    assert failed[1]["payload"]["refund_status"] == "FAILED"
    assert failed[1]["payload"]["failure_reason"] == "ISSUER_UNAVAILABLE"
    assert "failure_reason" not in failed[0]["payload"]

    assert get_refundable_amount_minor(payment, failed) == 12550

    retry = create_refund(payment, previous_refund_events=failed)

    assert retry[0]["transaction_id"] == "refund-txn-refund-001-002"
    assert retry[1]["event_type"] == "REFUND_COMPLETED"

    result = reconcile_refunds(payment, failed + retry)
    assert result["failed_refund_count"] == 1
    assert result["refund_count"] == 1
    assert result["fully_refunded"] is True


def test_pending_refund_holds_refundable_amount(payment):
    requested_only = create_refund(payment, 5000)[:1]

    assert get_refundable_amount_minor(payment, requested_only) == 7550

    result = reconcile_refunds(payment, requested_only)
    assert result["pending_amount"] == "50.00"
    assert result["refunded_amount"] == "0.00"
    assert result["fully_refunded"] is False


def test_delays_are_applied(payment):
    events = create_refund(
        payment,
        delay=timedelta(days=7),
        processing_delay=timedelta(minutes=2),
    )

    assert ts(events[0]) - ts(payment[-1]) >= timedelta(days=7)
    assert ts(events[1]) - ts(events[0]) >= timedelta(minutes=2)


def test_refund_follows_the_latest_earlier_event(payment):
    first = create_refund(payment, 5000, delay=timedelta(days=3))
    second = create_refund(
        payment, 1000, previous_refund_events=first, delay=timedelta(days=1)
    )

    assert ts(second[0]) - ts(first[-1]) >= timedelta(days=1)


def test_payment_with_only_capture_is_refundable(transaction):
    authorization = authorize_transaction(transaction)
    capture = capture_transaction(transaction, authorization)

    events = create_refund([authorization, capture], 100)

    assert ts(events[0]) > ts(capture)


def test_multi_capture_payment_refunds_aggregate_captured(transaction):
    authorization = authorize_transaction(transaction)
    first = capture_transaction(
        transaction, authorization, capture_amount_minor=5000
    )

    refunds = create_refund([authorization, first])
    assert refunds[0]["payload"]["refund_amount"] == "50.00"

    second = capture_transaction(
        transaction,
        authorization,
        capture_amount_minor=7550,
        previous_capture_events=[first],
    )

    assert get_refundable_amount_minor(
        [authorization, first, second], refunds
    ) == 7550


def test_declined_payment_cannot_be_refunded(transaction):
    transaction["amount_minor"] = 6_000_000
    declined = authorize_transaction(transaction)

    with pytest.raises(ValueError, match="Only approved"):
        create_refund([declined])


def test_uncaptured_payment_cannot_be_refunded(transaction):
    authorization = authorize_transaction(transaction)

    with pytest.raises(ValueError, match="no completed capture"):
        create_refund([authorization])


@pytest.mark.parametrize("amount", [0, -1, 1.5, "100", True])
def test_invalid_refund_amount_is_rejected(payment, amount):
    with pytest.raises(ValueError, match="positive integer"):
        create_refund(payment, amount)


def test_invalid_inputs_are_rejected(payment):
    with pytest.raises(ValueError, match="non-empty list"):
        create_refund([])

    with pytest.raises(ValueError, match="failure_reason"):
        create_refund(payment, failure_reason="BECAUSE")

    with pytest.raises(ValueError, match="cannot be negative"):
        create_refund(payment, delay=timedelta(seconds=-1))

    with pytest.raises(ValueError, match="cannot be negative"):
        create_refund(payment, processing_delay=timedelta(seconds=-1))

    with pytest.raises(ValueError, match="must be a timedelta"):
        create_refund(payment, delay=5)

    with pytest.raises(ValueError, match="payment lifecycle events"):
        create_refund(create_refund(payment))


def test_original_events_from_two_transactions_are_rejected(payment, transaction):
    other = deepcopy(payment[1])
    other["transaction_id"] = "txn-other"

    with pytest.raises(ValueError, match="same transaction"):
        create_refund([payment[0], other])


def test_refund_lifecycle_passes_the_lifecycle_validator(payment):
    refunds = create_refund(payment, 5000)
    refunds += create_refund(payment, 7550, previous_refund_events=refunds)

    validate_transaction_lifecycle([*payment, *refunds])
    validate_transaction_lifecycle(list(reversed([*payment, *refunds])))


def test_reconcile_detects_over_refund(payment):
    refunds = create_refund(payment)
    extra = deepcopy(refunds)

    for event in extra:
        event["transaction_id"] = "refund-txn-refund-001-002"
        event["payload"]["refund_id"] = "rfd-txn-refund-001-002"
        event["event_id"] = f"dup-{event['event_id']}"
        event["event_timestamp"] = (
            ts(event) + timedelta(hours=1)
        ).isoformat()

    with pytest.raises(ValueError, match="exceeds the captured"):
        reconcile_refunds(payment, refunds + extra)


def test_reconcile_detects_currency_mismatch(payment):
    refunds = create_refund(payment)

    for event in refunds:
        event["payload"]["currency_code"] = "EUR"

    with pytest.raises(ValueError, match="Currencies do not reconcile"):
        reconcile_refunds(payment, refunds)


def test_reconcile_detects_wrong_original_transaction(payment):
    refunds = create_refund(payment)
    refunds[0]["payload"]["original_transaction_id"] = "txn-other"

    with pytest.raises(ValueError, match="different original"):
        reconcile_refunds(payment, refunds)


def test_reconcile_detects_wrong_correlation_id(payment):
    refunds = create_refund(payment)

    for event in refunds:
        event["correlation_id"] = "corr-someone-else"

    with pytest.raises(ValueError, match="original correlation_id"):
        reconcile_refunds(payment, refunds)


def test_reconcile_detects_refund_before_capture(payment):
    refunds = create_refund(payment)

    refunds[0]["event_timestamp"] = payment[0]["event_timestamp"]

    with pytest.raises(ValueError, match="cannot precede"):
        reconcile_refunds(payment, refunds)


def test_reconcile_detects_status_event_mismatch(payment):
    refunds = create_refund(payment)
    refunds[1]["payload"]["refund_status"] = "REQUESTED"

    with pytest.raises(ValueError, match="does not match event type"):
        reconcile_refunds(payment, refunds)


def test_reconcile_rejects_refund_that_reuses_the_original_transaction_id(payment):
    refunds = create_refund(payment)

    for event in refunds:
        event["transaction_id"] = payment[0]["transaction_id"]

    with pytest.raises(ValueError, match="own transaction_id"):
        reconcile_refunds(payment, refunds)


def test_reconcile_rejects_empty_refunds(payment):
    with pytest.raises(ValueError, match="non-empty list"):
        reconcile_refunds(payment, [])
