import json
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.disputes.amounts import active_disputed_amount
from simulation.disputes.engine import (
    DISPUTE_WINDOW,
    advance_dispute,
    get_disputable_amount_minor,
    open_dispute,
    reconcile_disputes,
)
from simulation.refunds.engine import (
    create_refund,
    get_refundable_amount_minor,
    refunded_amount_for_payment,
)
from simulation.transactions.lifecycle import validate_transaction_lifecycle

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "schemas" / "events" / "payment-event.schema.json"
)

DAY = timedelta(days=1)


@pytest.fixture
def transaction():
    return {
        "transaction_id": "txn-dispute-001",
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
    authorization = authorize_transaction(transaction)
    return [authorization, capture_transaction(transaction, authorization)]


def ts(event):
    return datetime.fromisoformat(event["event_timestamp"])


def run(events, *steps):
    """Advance a dispute through (status, delay_in_days) steps."""
    events = list(events)

    for status, days in steps:
        events += advance_dispute(events, status, days * DAY)

    return events


def statuses(events):
    return [e["payload"]["dispute_status"] for e in events]


def tampered(events, **changes):
    events = deepcopy(events)
    for event in events:
        event["payload"].update(changes)
    return events


# ------------------------------- opening ---------------------------------

def test_open_dispute_has_own_transaction_and_shared_correlation(payment):
    (event,) = open_dispute(payment, 5000, "FRAUD", delay=10 * DAY)

    assert event["event_type"] == "DISPUTE_OPENED"
    assert event["event_sequence"] == 1
    assert event["transaction_id"] == "dispute-txn-dispute-001-001"
    assert event["correlation_id"] == payment[0]["correlation_id"]
    assert event["schema_version"] == "1.1"
    assert event["source_system"] == "dispute_service"

    assert event["payload"] == {
        "dispute_id": "dsp-txn-dispute-001-001",
        "original_transaction_id": "txn-dispute-001",
        "dispute_reason_code": "FRAUD",
        "disputed_amount": "50.00",
        "currency_code": "USD",
        "dispute_status": "OPENED",
    }

    assert ts(event) - ts(payment[-1]) >= 10 * DAY


def test_dispute_defaults_to_everything_disputable(payment):
    (event,) = open_dispute(payment)

    assert event["payload"]["disputed_amount"] == "125.50"
    assert event["payload"]["dispute_reason_code"] == "PRODUCT_NOT_RECEIVED"


def test_opening_is_reproducible(payment):
    assert open_dispute(payment, 5000) == open_dispute(payment, 5000)


# --------------------------- lifecycle paths -----------------------------

def test_chargeback_lost_by_the_merchant(payment, validator):
    events = run(
        open_dispute(payment, 5000, "FRAUD", delay=10 * DAY),
        ("UNDER_REVIEW", 2),
        ("CHARGEBACK_INITIATED", 5),
        ("CHARGEBACK_COMPLETED", 20),
    )

    assert statuses(events) == [
        "OPENED", "UNDER_REVIEW", "CHARGEBACK_INITIATED", "CHARGEBACK_COMPLETED",
    ]
    assert [e["event_type"] for e in events] == [
        "DISPUTE_OPENED", "DISPUTE_UPDATED", "CHARGEBACK_INITIATED",
        "CHARGEBACK_COMPLETED",
    ]
    assert [e["event_sequence"] for e in events] == [1, 2, 3, 4]
    assert {e["transaction_id"] for e in events} == {
        "dispute-txn-dispute-001-001"
    }
    assert len({e["event_id"] for e in events}) == 4

    assert "chargeback_id" not in events[0]["payload"]
    assert "chargeback_id" not in events[1]["payload"]
    assert events[2]["payload"]["chargeback_id"] == "cb-txn-dispute-001-001"
    assert events[3]["payload"]["chargeback_id"] == "cb-txn-dispute-001-001"

    assert events[2]["source_system"] == "chargeback_service"
    assert events[1]["source_system"] == "dispute_service"

    assert all(
        ts(b) > ts(a) for a, b in zip(events, events[1:])
    )

    for event in events:
        errors = list(validator.iter_errors(event))
        assert not errors, errors[0].message

    validate_transaction_lifecycle(events)


def test_chargeback_won_by_the_merchant(payment):
    events = run(
        open_dispute(payment, delay=DAY),
        ("CHARGEBACK_INITIATED", 3),
        ("CHARGEBACK_REVERSED", 30),
    )

    assert statuses(events)[-1] == "CHARGEBACK_REVERSED"
    validate_transaction_lifecycle(events)


@pytest.mark.parametrize(
    "steps",
    [
        [("WITHDRAWN", 2)],
        [("UNDER_REVIEW", 1), ("WITHDRAWN", 3)],
        [("UNDER_REVIEW", 1)],
        [("CHARGEBACK_INITIATED", 1)],
    ],
)
def test_other_legal_paths_validate(payment, steps):
    validate_transaction_lifecycle(run(open_dispute(payment), *steps))


def test_advance_uses_the_delay_after_the_latest_event(payment):
    opened = open_dispute(payment)
    (review,) = advance_dispute(opened, "UNDER_REVIEW", 3 * DAY)

    assert ts(review) - ts(opened[0]) >= 3 * DAY
    assert review["event_timestamp"] > opened[0]["event_timestamp"]


@pytest.mark.parametrize(
    "path,target",
    [
        ([], "CHARGEBACK_COMPLETED"),
        ([], "CHARGEBACK_REVERSED"),
        (["WITHDRAWN"], "CHARGEBACK_INITIATED"),
        (["CHARGEBACK_INITIATED", "CHARGEBACK_COMPLETED"], "WITHDRAWN"),
        (["CHARGEBACK_INITIATED", "CHARGEBACK_REVERSED"],
         "CHARGEBACK_COMPLETED"),
        (["UNDER_REVIEW"], "UNDER_REVIEW"),
        (["CHARGEBACK_INITIATED"], "WITHDRAWN"),
    ],
)
def test_illegal_transitions_are_rejected(payment, path, target):
    events = open_dispute(payment)

    for status in path:
        events += advance_dispute(events, status)

    with pytest.raises(ValueError, match="cannot move from"):
        advance_dispute(events, target)


@pytest.mark.parametrize("status", ["OPENED", "SETTLED", None, 5])
def test_advance_rejects_unknown_target_status(payment, status):
    with pytest.raises(ValueError, match="to_status must be one of"):
        advance_dispute(open_dispute(payment), status)


def test_advance_rejects_invalid_inputs(payment):
    with pytest.raises(ValueError, match="non-empty list"):
        advance_dispute([], "WITHDRAWN")

    with pytest.raises(ValueError, match="Only dispute events"):
        advance_dispute([payment[0]], "WITHDRAWN")

    with pytest.raises(ValueError, match="cannot be negative"):
        advance_dispute(open_dispute(payment), "WITHDRAWN", -DAY)

    first = open_dispute(payment, 5000)
    second = open_dispute(payment, 3000, previous_dispute_events=first)

    with pytest.raises(ValueError, match="belong to one dispute"):
        advance_dispute(first + second, "WITHDRAWN")


# ------------------------------- amounts ---------------------------------

def test_disputes_hold_amount_until_they_end_in_the_merchants_favour(payment):
    opened = open_dispute(payment, 5000)

    assert get_disputable_amount_minor(payment, opened) == 7550

    lost = run(opened, ("CHARGEBACK_INITIATED", 1), ("CHARGEBACK_COMPLETED", 1))
    assert get_disputable_amount_minor(payment, lost) == 7550

    withdrawn = run(opened, ("WITHDRAWN", 1))
    assert get_disputable_amount_minor(payment, withdrawn) == 12550

    won = run(opened, ("CHARGEBACK_INITIATED", 1), ("CHARGEBACK_REVERSED", 1))
    assert get_disputable_amount_minor(payment, won) == 12550


def test_second_dispute_accumulates_against_the_captured_amount(payment):
    first = open_dispute(payment, 5000)
    second = open_dispute(payment, previous_dispute_events=first)

    assert second[0]["payload"]["disputed_amount"] == "75.50"
    assert second[0]["transaction_id"] == "dispute-txn-dispute-001-002"
    assert second[0]["payload"]["dispute_id"] == "dsp-txn-dispute-001-002"

    assert get_disputable_amount_minor(payment, first + second) == 0

    result = reconcile_disputes(payment, first + second)
    assert result["dispute_count"] == 2
    assert result["open_amount"] == "125.50"
    assert result["remaining_disputable_amount"] == "0.00"


def test_dispute_cannot_exceed_the_disputable_amount(payment):
    first = open_dispute(payment, 10000)

    with pytest.raises(ValueError, match="exceeds the disputable"):
        open_dispute(payment, 2551, previous_dispute_events=first)

    with pytest.raises(ValueError, match="exceeds the disputable"):
        open_dispute(payment, 12551)


def test_fully_disputed_payment_cannot_be_disputed_again(payment):
    first = open_dispute(payment)

    with pytest.raises(ValueError, match="no disputable amount"):
        open_dispute(payment, previous_dispute_events=first)


def test_a_dispute_that_was_won_back_frees_the_amount_again(payment):
    won = run(
        open_dispute(payment),
        ("CHARGEBACK_INITIATED", 1),
        ("CHARGEBACK_REVERSED", 1),
    )

    again = open_dispute(payment, previous_dispute_events=won)

    assert again[0]["payload"]["disputed_amount"] == "125.50"
    assert again[0]["transaction_id"] == "dispute-txn-dispute-001-002"


@pytest.mark.parametrize("amount", [0, -1, 1.5, "100", True])
def test_invalid_dispute_amount_is_rejected(payment, amount):
    with pytest.raises(ValueError, match="positive integer"):
        open_dispute(payment, amount)


def test_invalid_reason_and_delay_are_rejected(payment):
    with pytest.raises(ValueError, match="reason must be one of"):
        open_dispute(payment, reason="BECAUSE")

    with pytest.raises(ValueError, match="cannot be negative"):
        open_dispute(payment, delay=-DAY)

    with pytest.raises(ValueError, match="must be a timedelta"):
        open_dispute(payment, delay=5)


# --------------------------- original payment ----------------------------

def test_uncaptured_payment_cannot_be_disputed(payment):
    with pytest.raises(ValueError, match="no completed capture"):
        open_dispute([payment[0]])


def test_declined_payment_cannot_be_disputed(transaction):
    transaction["amount_minor"] = 6_000_000
    declined = authorize_transaction(transaction)

    with pytest.raises(ValueError, match="Only approved"):
        open_dispute([declined])


def test_dispute_window(payment):
    open_dispute(payment, delay=DISPUTE_WINDOW - DAY)

    with pytest.raises(ValueError, match="window has closed"):
        open_dispute(payment, delay=DISPUTE_WINDOW + DAY)


# --------------------------- refund interplay ----------------------------

def test_refunded_money_cannot_be_disputed(payment):
    refund = create_refund(payment, 4000)

    assert get_disputable_amount_minor(payment, None, refund) == 8550

    with pytest.raises(ValueError, match="exceeds the disputable"):
        open_dispute(payment, 8551, refund_events=refund)

    (event,) = open_dispute(payment, refund_events=refund)
    assert event["payload"]["disputed_amount"] == "85.50"


def test_failed_refunds_do_not_reduce_the_disputable_amount(payment):
    failed = create_refund(payment, 4000, failure_reason="CARD_CLOSED")

    assert get_disputable_amount_minor(payment, None, failed) == 12550


def test_disputed_money_cannot_be_refunded(payment):
    dispute = open_dispute(payment, 5000)

    assert get_refundable_amount_minor(payment, None, dispute) == 7550

    with pytest.raises(ValueError, match="exceeds the refundable"):
        create_refund(payment, 7551, dispute_events=dispute)

    refund = create_refund(payment, dispute_events=dispute)
    assert refund[0]["payload"]["refund_amount"] == "75.50"


def test_withdrawn_dispute_releases_the_money_for_refunds(payment):
    withdrawn = run(open_dispute(payment, 5000), ("WITHDRAWN", 1))

    assert get_refundable_amount_minor(payment, None, withdrawn) == 12550


def test_refund_without_disputes_is_unchanged(payment):
    assert create_refund(payment, 4000) == create_refund(
        payment, 4000, dispute_events=None
    )
    assert create_refund(payment, 4000) == create_refund(
        payment, 4000, dispute_events=[]
    )


def test_refunded_amount_for_payment_counts_each_refund_once(payment):
    refund = create_refund(payment, 4000)
    failed = create_refund(
        payment, 1000, previous_refund_events=refund, failure_reason="CARD_CLOSED"
    )

    assert refunded_amount_for_payment(refund + failed, "txn-dispute-001", "USD") == Decimal("40.00")
    assert refunded_amount_for_payment(None, "txn-dispute-001", "USD") == 0

    with pytest.raises(ValueError, match="another transaction"):
        refunded_amount_for_payment(refund, "txn-other", "USD")

    with pytest.raises(ValueError, match="currency"):
        refunded_amount_for_payment(refund, "txn-dispute-001", "EUR")

    with pytest.raises(ValueError, match="Only refund events"):
        refunded_amount_for_payment([payment[0]], "txn-dispute-001", "USD")


def test_active_disputed_amount_counts_each_dispute_once(payment):
    events = run(open_dispute(payment, 5000), ("UNDER_REVIEW", 1))

    assert active_disputed_amount(events, "txn-dispute-001", "USD") == Decimal("50.00")
    assert active_disputed_amount(None, "txn-dispute-001", "USD") == 0

    with pytest.raises(ValueError, match="another transaction"):
        active_disputed_amount(events, "txn-other", "USD")

    with pytest.raises(ValueError, match="currency"):
        active_disputed_amount(events, "txn-dispute-001", "EUR")

    with pytest.raises(ValueError, match="Only dispute events"):
        active_disputed_amount([payment[0]], "txn-dispute-001", "USD")


# ----------------------------- reconciliation ----------------------------

def test_reconcile_reports_amounts_by_outcome(payment):
    lost = run(
        open_dispute(payment, 3000),
        ("CHARGEBACK_INITIATED", 1),
        ("CHARGEBACK_COMPLETED", 1),
    )
    won = run(
        open_dispute(payment, 2000, previous_dispute_events=lost),
        ("CHARGEBACK_INITIATED", 1),
        ("CHARGEBACK_REVERSED", 1),
    )
    withdrawn = run(
        open_dispute(payment, 1000, previous_dispute_events=lost + won),
        ("WITHDRAWN", 1),
    )
    pending = open_dispute(
        payment, 500, previous_dispute_events=lost + won + withdrawn
    )
    refund = create_refund(payment, 1000)

    result = reconcile_disputes(
        payment, lost + won + withdrawn + pending, refund
    )

    assert result == {
        "original_transaction_id": "txn-dispute-001",
        "correlation_id": payment[0]["correlation_id"],
        "currency": "USD",
        "captured_amount": "125.50",
        "refunded_amount": "10.00",
        "dispute_count": 4,
        "open_amount": "5.00",
        "charged_back_amount": "30.00",
        "won_amount": "20.00",
        "withdrawn_amount": "10.00",
        "remaining_disputable_amount": "80.50",
        "reconciled": True,
    }


def test_reconcile_detects_disputes_and_refunds_exceeding_capture(payment):
    dispute = open_dispute(payment, 10000)
    refund = create_refund(payment, 5000)

    with pytest.raises(ValueError, match="exceed the captured"):
        reconcile_disputes(payment, dispute, refund)


def test_reconcile_detects_over_disputing(payment):
    first = open_dispute(payment)
    extra = deepcopy(first)
    extra[0]["transaction_id"] = "dispute-txn-dispute-001-002"
    extra[0]["payload"]["dispute_id"] = "dsp-txn-dispute-001-002"
    extra[0]["event_id"] = "other-id"

    with pytest.raises(ValueError, match="exceed the captured"):
        reconcile_disputes(payment, first + extra)


def test_reconcile_detects_currency_mismatch(payment):
    events = tampered(open_dispute(payment), currency_code="EUR")

    with pytest.raises(ValueError, match="Currencies do not reconcile"):
        reconcile_disputes(payment, events)


def test_reconcile_detects_wrong_original_transaction(payment):
    events = tampered(
        open_dispute(payment), original_transaction_id="txn-other"
    )

    with pytest.raises(ValueError, match="different original"):
        reconcile_disputes(payment, events)


def test_reconcile_detects_wrong_correlation_id(payment):
    events = open_dispute(payment)
    events[0]["correlation_id"] = "corr-someone-else"

    with pytest.raises(ValueError, match="original correlation_id"):
        reconcile_disputes(payment, events)


def test_reconcile_detects_dispute_before_capture(payment):
    events = open_dispute(payment)
    events[0]["event_timestamp"] = payment[1]["event_timestamp"]

    with pytest.raises(ValueError, match="cannot precede"):
        reconcile_disputes(payment, events)


def test_reconcile_detects_dispute_outside_the_window(payment):
    events = open_dispute(payment)
    late = ts(payment[1]) + DISPUTE_WINDOW + DAY
    events[0]["event_timestamp"] = late.isoformat()

    with pytest.raises(ValueError, match="dispute window"):
        reconcile_disputes(payment, events)


def test_reconcile_detects_invalid_reason(payment):
    events = tampered(open_dispute(payment), dispute_reason_code="BECAUSE")

    with pytest.raises(ValueError, match="valid dispute_reason_code"):
        reconcile_disputes(payment, events)


def test_reconcile_detects_status_event_mismatch(payment):
    events = run(open_dispute(payment), ("UNDER_REVIEW", 1))
    events[1]["event_type"] = "CHARGEBACK_INITIATED"

    with pytest.raises(ValueError, match="does not match event type"):
        reconcile_disputes(payment, events)


def test_reconcile_detects_illegal_status_order(payment):
    events = run(
        open_dispute(payment),
        ("CHARGEBACK_INITIATED", 1),
        ("CHARGEBACK_COMPLETED", 1),
    )
    events[2]["payload"]["dispute_status"] = "WITHDRAWN"
    events[2]["event_type"] = "DISPUTE_UPDATED"

    with pytest.raises(ValueError, match="unexpected status order"):
        reconcile_disputes(payment, events)


def test_reconcile_detects_amount_changing_between_events(payment):
    events = run(open_dispute(payment, 5000), ("UNDER_REVIEW", 1))
    events[1]["payload"]["disputed_amount"] = "60.00"

    with pytest.raises(ValueError, match="disputed_amount changed"):
        reconcile_disputes(payment, events)


def test_reconcile_detects_missing_or_unexpected_chargeback_id(payment):
    events = run(open_dispute(payment), ("CHARGEBACK_INITIATED", 1))
    del events[1]["payload"]["chargeback_id"]

    with pytest.raises(ValueError, match="chargeback_id is required"):
        reconcile_disputes(payment, events)

    events = open_dispute(payment)
    events[0]["payload"]["chargeback_id"] = "cb-x"

    with pytest.raises(ValueError, match="chargeback_id is required"):
        reconcile_disputes(payment, events)


def test_reconcile_detects_changed_chargeback_id(payment):
    events = run(
        open_dispute(payment),
        ("CHARGEBACK_INITIATED", 1),
        ("CHARGEBACK_COMPLETED", 1),
    )
    events[2]["payload"]["chargeback_id"] = "cb-other"

    with pytest.raises(ValueError, match="one chargeback_id"):
        reconcile_disputes(payment, events)


def test_reconcile_detects_non_increasing_timestamps(payment):
    events = run(open_dispute(payment), ("UNDER_REVIEW", 1))
    events[1]["event_timestamp"] = events[0]["event_timestamp"]

    with pytest.raises(ValueError, match="strictly increase"):
        reconcile_disputes(payment, events)


def test_reconcile_rejects_dispute_reusing_the_original_transaction_id(payment):
    events = open_dispute(payment)
    events[0]["transaction_id"] = payment[0]["transaction_id"]

    with pytest.raises(ValueError, match="own transaction_id"):
        reconcile_disputes(payment, events)


def test_reconcile_rejects_two_disputes_sharing_a_transaction(payment):
    first = open_dispute(payment, 5000)
    second = open_dispute(payment, 3000, previous_dispute_events=first)
    second[0]["transaction_id"] = first[0]["transaction_id"]

    with pytest.raises(ValueError, match="more than one dispute"):
        reconcile_disputes(payment, first + second)


def test_reconcile_rejects_empty_and_wrong_event_types(payment):
    with pytest.raises(ValueError, match="non-empty list"):
        reconcile_disputes(payment, [])

    with pytest.raises(ValueError, match="Only dispute events"):
        reconcile_disputes(payment, [payment[0]])
