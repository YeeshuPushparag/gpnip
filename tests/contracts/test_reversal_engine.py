import json
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.clearing.engine import clear_capture
from simulation.reversals.engine import (
    create_reversal,
    get_reversible_amount_minor,
    reconcile_reversals,
)
from simulation.settlement.engine import settle_clearing
from simulation.transactions.lifecycle import validate_transaction_lifecycle
from simulation.transactions.reconciliation import (
    reconcile_payment_lifecycle,
)

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "schemas" / "events" / "payment-event.schema.json"
)


@pytest.fixture
def transaction():
    return {
        "transaction_id": "txn-reversal-001",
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
def authorization(transaction):
    return authorize_transaction(transaction)


@pytest.fixture
def uncaptured(authorization):
    """Authorized but never captured."""
    return [authorization]


@pytest.fixture
def partly_captured(transaction, authorization):
    """Authorization, one partial capture (50.00 of 125.50), cleared, settled."""
    capture = capture_transaction(
        transaction, authorization, capture_amount_minor=5000
    )
    clearing = clear_capture(capture)
    settlement = settle_clearing(clearing)
    return [authorization, capture, clearing, settlement]


def ts(event):
    return datetime.fromisoformat(event["event_timestamp"])


def test_full_reversal_has_own_transaction_and_shared_correlation(uncaptured):
    requested, completed = create_reversal(uncaptured)

    assert [requested["event_type"], completed["event_type"]] == [
        "REVERSAL_REQUESTED",
        "REVERSAL_COMPLETED",
    ]
    assert [requested["event_sequence"], completed["event_sequence"]] == [1, 2]

    for event in (requested, completed):
        assert event["transaction_id"] == "reversal-txn-reversal-001-001"
        assert event["correlation_id"] == uncaptured[0]["correlation_id"]
        assert event["schema_version"] == "1.1"
        assert event["source_system"] == "reversal_service"

        payload = event["payload"]
        assert payload["reversal_id"] == "rev-txn-reversal-001-001"
        assert payload["original_transaction_id"] == "txn-reversal-001"
        assert payload["authorization_id"] == "auth-txn-reversal-001"
        assert payload["reversal_amount"] == "125.50"
        assert payload["currency_code"] == "USD"
        assert payload["reversal_reason"] == "CUSTOMER_CANCELLED"

    assert requested["payload"]["reversal_status"] == "REQUESTED"
    assert completed["payload"]["reversal_status"] == "COMPLETED"
    assert ts(requested) > ts(uncaptured[0])
    assert ts(completed) > ts(requested)


def test_reversal_events_match_schema(uncaptured, validator):
    for event in create_reversal(uncaptured, reason="TIMEOUT"):
        errors = list(validator.iter_errors(event))
        assert not errors, "\n".join(e.message for e in errors)


def test_reversal_is_reproducible(uncaptured):
    assert create_reversal(uncaptured, 5000) == create_reversal(uncaptured, 5000)


def test_partial_reversals_accumulate_to_the_authorized_amount(uncaptured):
    first = create_reversal(uncaptured, 5000)
    assert get_reversible_amount_minor(uncaptured, first) == 7550

    second = create_reversal(uncaptured, previous_reversal_events=first)

    assert second[0]["payload"]["reversal_amount"] == "75.50"
    assert second[0]["transaction_id"] == "reversal-txn-reversal-001-002"
    assert ts(second[0]) > ts(first[-1])

    ids = [e["event_id"] for e in first + second]
    assert len(ids) == len(set(ids))

    result = reconcile_reversals(uncaptured, first + second)

    assert result["authorized_amount"] == "125.50"
    assert result["reversed_amount"] == "125.50"
    assert result["remaining_amount"] == "0.00"
    assert result["reversal_count"] == 2
    assert result["fully_reversed"] is True
    assert result["authorization_closed"] is True
    assert result["reconciled"] is True


def test_reversal_cannot_exceed_the_reversible_amount(uncaptured):
    first = create_reversal(uncaptured, 10000)

    with pytest.raises(ValueError, match="exceeds the reversible"):
        create_reversal(uncaptured, 2551, previous_reversal_events=first)

    with pytest.raises(ValueError, match="exceeds the reversible"):
        create_reversal(uncaptured, 12551)


def test_fully_reversed_authorization_cannot_be_reversed_again(uncaptured):
    first = create_reversal(uncaptured)

    assert get_reversible_amount_minor(uncaptured, first) == 0

    with pytest.raises(ValueError, match="no reversible amount"):
        create_reversal(uncaptured, previous_reversal_events=first)


def test_remaining_hold_of_a_partly_captured_payment_can_be_released(
    partly_captured,
):
    assert get_reversible_amount_minor(partly_captured) == 7550

    reversal = create_reversal(
        partly_captured, reason="ORDER_PARTIALLY_FULFILLED"
    )

    assert reversal[0]["payload"]["reversal_amount"] == "75.50"

    result = reconcile_reversals(partly_captured, reversal)

    assert result["captured_amount"] == "50.00"
    assert result["reversed_amount"] == "75.50"
    assert result["authorization_closed"] is True
    assert result["fully_reversed"] is False


def test_reversal_follows_the_last_capture_not_later_settlement(
    transaction, authorization
):
    capture = capture_transaction(
        transaction, authorization, capture_amount_minor=5000
    )
    clearing = clear_capture(capture, delay=timedelta(hours=10))
    settlement = settle_clearing(clearing, delay=timedelta(days=2))

    reversal = create_reversal([authorization, capture, clearing, settlement])

    assert ts(capture) < ts(reversal[0]) < ts(clearing)


def test_original_payment_still_reconciles_after_a_partial_reversal(
    partly_captured,
):
    reversal = create_reversal(partly_captured)

    result = reconcile_payment_lifecycle(partly_captured)
    assert result["outcome"] == "SETTLED"
    assert result["amount"] == "50.00"

    validate_transaction_lifecycle([*partly_captured, *reversal])


def test_fully_captured_payment_has_nothing_to_reverse(transaction, authorization):
    capture = capture_transaction(transaction, authorization)

    assert get_reversible_amount_minor([authorization, capture]) == 0

    with pytest.raises(ValueError, match="no reversible amount"):
        create_reversal([authorization, capture])


def test_pending_reversal_holds_the_amount(uncaptured):
    requested_only = create_reversal(uncaptured, 5000)[:1]

    assert get_reversible_amount_minor(uncaptured, requested_only) == 7550

    result = reconcile_reversals(uncaptured, requested_only)
    assert result["pending_amount"] == "50.00"
    assert result["reversed_amount"] == "0.00"
    assert result["authorization_closed"] is False


def test_delays_are_applied(uncaptured):
    events = create_reversal(
        uncaptured,
        delay=timedelta(hours=3),
        processing_delay=timedelta(minutes=2),
    )

    assert ts(events[0]) - ts(uncaptured[0]) >= timedelta(hours=3)
    assert ts(events[1]) - ts(events[0]) >= timedelta(minutes=2)


# ----------------------- capture respects reversals -----------------------

def test_capture_is_blocked_after_a_full_reversal(
    transaction, authorization, uncaptured
):
    reversal = create_reversal(uncaptured)

    with pytest.raises(ValueError, match="no remaining amount"):
        capture_transaction(
            transaction, authorization, reversal_events=reversal
        )


def test_capture_is_limited_to_what_was_not_reversed(
    transaction, authorization, uncaptured
):
    reversal = create_reversal(uncaptured, 5000)

    capture = capture_transaction(
        transaction, authorization, reversal_events=reversal
    )
    assert capture["payload"]["capture_amount"] == "75.50"

    with pytest.raises(ValueError, match="exceeds the remaining"):
        capture_transaction(
            transaction,
            authorization,
            capture_amount_minor=7551,
            reversal_events=reversal,
        )


def test_reversal_events_are_counted_once_per_reversal(
    transaction, authorization, uncaptured
):
    # Requested and completed events of one reversal must not double count.
    reversal = create_reversal(uncaptured, 5000)

    capture = capture_transaction(
        transaction, authorization,
        capture_amount_minor=7550, reversal_events=reversal,
    )

    assert capture["payload"]["capture_amount"] == "75.50"


def test_capture_without_reversals_is_unchanged(transaction, authorization):
    assert capture_transaction(transaction, authorization) == (
        capture_transaction(transaction, authorization, reversal_events=None)
    )
    assert capture_transaction(transaction, authorization) == (
        capture_transaction(transaction, authorization, reversal_events=[])
    )


def test_capture_rejects_foreign_or_invalid_reversal_events(
    transaction, authorization, uncaptured
):
    reversal = create_reversal(uncaptured)

    other = deepcopy(reversal)
    for event in other:
        event["payload"]["original_transaction_id"] = "txn-other"

    with pytest.raises(ValueError, match="another transaction"):
        capture_transaction(transaction, authorization, reversal_events=other)

    with pytest.raises(ValueError, match="Only reversal events"):
        capture_transaction(
            transaction, authorization, reversal_events=[authorization]
        )


# ------------------------------ validation --------------------------------

def test_declined_payment_cannot_be_reversed(transaction):
    transaction["amount_minor"] = 6_000_000
    declined = authorize_transaction(transaction)

    with pytest.raises(ValueError, match="Only approved"):
        create_reversal([declined])


@pytest.mark.parametrize("amount", [0, -1, 1.5, "100", True])
def test_invalid_reversal_amount_is_rejected(uncaptured, amount):
    with pytest.raises(ValueError, match="positive integer"):
        create_reversal(uncaptured, amount)


def test_invalid_inputs_are_rejected(uncaptured):
    with pytest.raises(ValueError, match="non-empty list"):
        create_reversal([])

    with pytest.raises(ValueError, match="reason must be one of"):
        create_reversal(uncaptured, reason="BECAUSE")

    with pytest.raises(ValueError, match="cannot be negative"):
        create_reversal(uncaptured, delay=timedelta(seconds=-1))

    with pytest.raises(ValueError, match="must be a timedelta"):
        create_reversal(uncaptured, processing_delay=5)

    with pytest.raises(ValueError, match="payment lifecycle events"):
        create_reversal(create_reversal(uncaptured))


def test_reversal_lifecycle_passes_the_lifecycle_validator(partly_captured):
    reversal = create_reversal(partly_captured)

    validate_transaction_lifecycle([*partly_captured, *reversal])
    validate_transaction_lifecycle(list(reversed([*partly_captured, *reversal])))


# ------------------------------ reconciliation ----------------------------

def tampered(events, **changes):
    events = deepcopy(events)
    for event in events:
        event["payload"].update(changes)
    return events


def test_reconcile_detects_over_reversal(uncaptured):
    reversal = create_reversal(uncaptured)
    extra = deepcopy(reversal)

    for event in extra:
        event["transaction_id"] = "reversal-txn-reversal-001-002"
        event["payload"]["reversal_id"] = "rev-txn-reversal-001-002"
        event["event_id"] = f"dup-{event['event_id']}"
        event["event_timestamp"] = (ts(event) + timedelta(hours=1)).isoformat()

    with pytest.raises(ValueError, match="exceed the authorized"):
        reconcile_reversals(uncaptured, reversal + extra)


def test_reconcile_detects_capture_plus_reversal_over_authorization(
    partly_captured,
):
    reversal = tampered(create_reversal(partly_captured), reversal_amount="80.00")

    with pytest.raises(ValueError, match="exceed the authorized"):
        reconcile_reversals(partly_captured, reversal)


def test_reconcile_detects_currency_mismatch(uncaptured):
    reversal = tampered(create_reversal(uncaptured), currency_code="EUR")

    with pytest.raises(ValueError, match="Currencies do not reconcile"):
        reconcile_reversals(uncaptured, reversal)


def test_reconcile_detects_wrong_original_transaction(uncaptured):
    reversal = tampered(
        create_reversal(uncaptured), original_transaction_id="txn-other"
    )

    with pytest.raises(ValueError, match="different original"):
        reconcile_reversals(uncaptured, reversal)


def test_reconcile_detects_wrong_authorization(uncaptured):
    reversal = tampered(create_reversal(uncaptured), authorization_id="auth-x")

    with pytest.raises(ValueError, match="different authorization"):
        reconcile_reversals(uncaptured, reversal)


def test_reconcile_detects_wrong_correlation_id(uncaptured):
    reversal = create_reversal(uncaptured)

    for event in reversal:
        event["correlation_id"] = "corr-someone-else"

    with pytest.raises(ValueError, match="original correlation_id"):
        reconcile_reversals(uncaptured, reversal)


def test_reconcile_detects_reversal_before_authorization(uncaptured):
    reversal = create_reversal(uncaptured)
    reversal[0]["event_timestamp"] = uncaptured[0]["event_timestamp"]

    with pytest.raises(ValueError, match="cannot precede"):
        reconcile_reversals(uncaptured, reversal)


def test_reconcile_detects_status_event_mismatch(uncaptured):
    reversal = create_reversal(uncaptured)
    reversal[1]["payload"]["reversal_status"] = "REQUESTED"

    with pytest.raises(ValueError, match="does not match event type"):
        reconcile_reversals(uncaptured, reversal)


def test_reconcile_detects_invalid_reason(uncaptured):
    reversal = tampered(create_reversal(uncaptured), reversal_reason="BECAUSE")

    with pytest.raises(ValueError, match="valid reversal_reason"):
        reconcile_reversals(uncaptured, reversal)


def test_reconcile_rejects_reversal_reusing_the_original_transaction_id(
    uncaptured,
):
    reversal = create_reversal(uncaptured)

    for event in reversal:
        event["transaction_id"] = uncaptured[0]["transaction_id"]

    with pytest.raises(ValueError, match="own transaction_id"):
        reconcile_reversals(uncaptured, reversal)


def test_reconcile_rejects_empty_and_wrong_event_types(uncaptured):
    with pytest.raises(ValueError, match="non-empty list"):
        reconcile_reversals(uncaptured, [])

    with pytest.raises(ValueError, match="Only reversal events"):
        reconcile_reversals(uncaptured, [uncaptured[0]])
