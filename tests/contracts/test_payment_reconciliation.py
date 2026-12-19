
import pytest

from simulation.transactions.reconciliation import (
    reconcile_payment_lifecycle,
)


@pytest.fixture
def payment_events():
    return [
        {
            "event_id": "event-auth-001",
            "transaction_id": "txn-recon-001",
            "correlation_id": "corr-recon-001",
            "event_type": "AUTHORIZATION_APPROVED",
            "event_timestamp": "2026-12-01T10:00:00+00:00",
            "event_sequence": 1,
            "payload": {
                "authorization_id": "auth-001",
                "authorization_status": "APPROVED",
                "requested_amount": "125.50",
                "currency_code": "USD",
            },
        },
        {
            "event_id": "event-capture-001",
            "transaction_id": "txn-recon-001",
            "correlation_id": "corr-recon-001",
            "event_type": "CAPTURE_COMPLETED",
            "event_timestamp": "2026-12-01T10:00:01+00:00",
            "event_sequence": 2,
            "payload": {
                "capture_id": "capture-001",
                "authorization_id": "auth-001",
                "capture_amount": "125.50",
                "currency_code": "USD",
                "capture_status": "COMPLETED",
            },
        },
        {
            "event_id": "event-clearing-001",
            "transaction_id": "txn-recon-001",
            "correlation_id": "corr-recon-001",
            "event_type": "CLEARING_ACCEPTED",
            "event_timestamp": "2026-12-01T10:00:02+00:00",
            "event_sequence": 3,
            "payload": {
                "clearing_id": "clearing-001",
                "capture_id": "capture-001",
                "clearing_amount": "125.50",
                "currency_code": "USD",
                "clearing_status": "ACCEPTED",
            },
        },
        {
            "event_id": "event-settlement-001",
            "transaction_id": "txn-recon-001",
            "correlation_id": "corr-recon-001",
            "event_type": "SETTLEMENT_COMPLETED",
            "event_timestamp": "2026-12-01T10:00:03+00:00",
            "event_sequence": 4,
            "payload": {
                "settlement_id": "settlement-001",
                "clearing_id": "clearing-001",
                "settlement_amount": "125.50",
                "settlement_currency": "USD",
                "settlement_status": "COMPLETED",
                "settlement_timestamp": "2026-12-01T10:00:03+00:00",
            },
        },
    ]


@pytest.fixture
def multi_capture_payment_events():
    transaction_id = "txn-multi-001"
    correlation_id = "corr-multi-001"

    return [
        {
            "event_id": "event-auth-multi",
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_type": "AUTHORIZATION_APPROVED",
            "event_timestamp": "2026-12-01T10:00:00+00:00",
            "event_sequence": 1,
            "payload": {
                "authorization_id": "auth-multi",
                "authorization_status": "APPROVED",
                "requested_amount": "125.50",
                "currency_code": "USD",
            },
        },
        {
            "event_id": "event-capture-multi-001",
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_type": "CAPTURE_COMPLETED",
            "event_timestamp": "2026-12-01T10:00:01+00:00",
            "event_sequence": 2,
            "payload": {
                "capture_id": "capture-multi-001",
                "authorization_id": "auth-multi",
                "capture_amount": "50.00",
                "currency_code": "USD",
                "capture_status": "COMPLETED",
            },
        },
        {
            "event_id": "event-capture-multi-002",
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_type": "CAPTURE_COMPLETED",
            "event_timestamp": "2026-12-01T10:00:02+00:00",
            "event_sequence": 3,
            "payload": {
                "capture_id": "capture-multi-002",
                "authorization_id": "auth-multi",
                "capture_amount": "75.50",
                "currency_code": "USD",
                "capture_status": "COMPLETED",
            },
        },
        {
            "event_id": "event-clearing-multi-001",
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_type": "CLEARING_ACCEPTED",
            "event_timestamp": "2026-12-01T10:00:03+00:00",
            "event_sequence": 4,
            "payload": {
                "clearing_id": "clearing-multi-001",
                "capture_id": "capture-multi-001",
                "clearing_amount": "50.00",
                "currency_code": "USD",
                "clearing_status": "ACCEPTED",
            },
        },
        {
            "event_id": "event-clearing-multi-002",
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_type": "CLEARING_ACCEPTED",
            "event_timestamp": "2026-12-01T10:00:04+00:00",
            "event_sequence": 5,
            "payload": {
                "clearing_id": "clearing-multi-002",
                "capture_id": "capture-multi-002",
                "clearing_amount": "75.50",
                "currency_code": "USD",
                "clearing_status": "ACCEPTED",
            },
        },
        {
            "event_id": "event-settlement-multi-001",
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_type": "SETTLEMENT_COMPLETED",
            "event_timestamp": "2026-12-01T10:00:05+00:00",
            "event_sequence": 6,
            "payload": {
                "settlement_id": "settlement-multi-001",
                "clearing_id": "clearing-multi-001",
                "settlement_amount": "50.00",
                "settlement_currency": "USD",
                "settlement_status": "COMPLETED",
                "settlement_timestamp": "2026-12-01T10:00:05+00:00",
            },
        },
        {
            "event_id": "event-settlement-multi-002",
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_type": "SETTLEMENT_COMPLETED",
            "event_timestamp": "2026-12-01T10:00:06+00:00",
            "event_sequence": 7,
            "payload": {
                "settlement_id": "settlement-multi-002",
                "clearing_id": "clearing-multi-002",
                "settlement_amount": "75.50",
                "settlement_currency": "USD",
                "settlement_status": "COMPLETED",
                "settlement_timestamp": "2026-12-01T10:00:06+00:00",
            },
        },
    ]


# Existing single-capture tests

def test_complete_payment_lifecycle_reconciles(payment_events):
    result = reconcile_payment_lifecycle(payment_events)

    assert result["outcome"] == "SETTLED"
    assert result["event_count"] == 4
    assert result["amount"] == "125.50"
    assert result["currency"] == "USD"
    assert result["reconciled"] is True


def test_out_of_order_arrival_is_reconciled(payment_events):
    shuffled = [
        payment_events[3],
        payment_events[1],
        payment_events[0],
        payment_events[2],
    ]

    result = reconcile_payment_lifecycle(shuffled)

    assert result["reconciled"] is True
    assert result["outcome"] == "SETTLED"


def test_declined_transaction_is_terminal():
    events = [
        {
            "event_id": "event-declined-001",
            "transaction_id": "txn-declined-001",
            "correlation_id": "corr-declined-001",
            "event_type": "AUTHORIZATION_DECLINED",
            "event_timestamp": "2026-12-01T10:00:00+00:00",
            "event_sequence": 1,
            "payload": {
                "authorization_id": "auth-declined-001",
                "authorization_status": "DECLINED",
                "requested_amount": "125.50",
                "currency_code": "USD",
            },
        }
    ]

    result = reconcile_payment_lifecycle(events)

    assert result["outcome"] == "DECLINED"
    assert result["event_count"] == 1
    assert result["reconciled"] is True


def test_amount_mismatch_is_rejected(payment_events):
    payment_events[2]["payload"]["clearing_amount"] = "120.00"

    with pytest.raises(ValueError, match="amounts do not reconcile"):
        reconcile_payment_lifecycle(payment_events)


def test_currency_mismatch_is_rejected(payment_events):
    payment_events[3]["payload"]["settlement_currency"] = "EUR"

    with pytest.raises(ValueError, match="Currencies do not reconcile"):
        reconcile_payment_lifecycle(payment_events)


def test_broken_capture_authorization_reference_is_rejected(payment_events):
    payment_events[1]["payload"]["authorization_id"] = "auth-wrong"

    with pytest.raises(ValueError, match="different authorization"):
        reconcile_payment_lifecycle(payment_events)


def test_missing_lifecycle_stage_is_rejected(payment_events):
    with pytest.raises(ValueError, match="Invalid payment lifecycle"):
        reconcile_payment_lifecycle(payment_events[:3])


def test_duplicate_event_sequence_is_rejected(payment_events):
    payment_events[2]["event_sequence"] = 2

    with pytest.raises(ValueError, match="contiguous"):
        reconcile_payment_lifecycle(payment_events)


def test_non_increasing_timestamps_are_rejected(payment_events):
    payment_events[2]["event_timestamp"] = (
        payment_events[1]["event_timestamp"]
    )

    with pytest.raises(ValueError, match="strictly increase"):
        reconcile_payment_lifecycle(payment_events)


def test_duplicate_event_id_is_rejected(payment_events):
    payment_events[1]["event_id"] = payment_events[0]["event_id"]

    with pytest.raises(ValueError, match="Duplicate event_id"):
        reconcile_payment_lifecycle(payment_events)


def test_settlement_timestamp_mismatch_is_rejected(payment_events):
    payment_events[3]["payload"]["settlement_timestamp"] = (
        "2026-12-01T10:00:04+00:00"
    )

    with pytest.raises(ValueError, match="must match"):
        reconcile_payment_lifecycle(payment_events)


# New multi-capture reconciliation tests

def test_multiple_captures_reconcile(multi_capture_payment_events):
    result = reconcile_payment_lifecycle(
        multi_capture_payment_events
    )

    assert result["outcome"] == "SETTLED"
    assert result["event_count"] == 7
    assert result["amount"] == "125.50"
    assert result["currency"] == "USD"
    assert result["reconciled"] is True


def test_multiple_captures_support_out_of_order_arrival(
    multi_capture_payment_events,
):
    shuffled = [
        multi_capture_payment_events[6],
        multi_capture_payment_events[2],
        multi_capture_payment_events[4],
        multi_capture_payment_events[0],
        multi_capture_payment_events[5],
        multi_capture_payment_events[1],
        multi_capture_payment_events[3],
    ]

    result = reconcile_payment_lifecycle(shuffled)

    assert result["reconciled"] is True
    assert result["outcome"] == "SETTLED"
    assert result["event_count"] == 7


def test_partial_capture_amount_is_reconciled(
    multi_capture_payment_events,
):
    multi_capture_payment_events[2]["payload"]["capture_amount"] = "25.00"
    multi_capture_payment_events[4]["payload"]["clearing_amount"] = "25.00"
    multi_capture_payment_events[6]["payload"]["settlement_amount"] = "25.00"

    result = reconcile_payment_lifecycle(
        multi_capture_payment_events
    )

    assert result["reconciled"] is True
    assert result["amount"] == "75.00"


def test_total_captures_cannot_exceed_authorization(
    multi_capture_payment_events,
):
    multi_capture_payment_events[2]["payload"]["capture_amount"] = "100.00"

    with pytest.raises(
        ValueError,
        match="exceeds the authorized amount",
    ):
        reconcile_payment_lifecycle(multi_capture_payment_events)


def test_capture_cannot_have_multiple_clearings(
    multi_capture_payment_events,
):
    multi_capture_payment_events[4]["payload"]["capture_id"] = (
        "capture-multi-001"
    )

    with pytest.raises(
        ValueError,
        match="multiple clearing records",
    ):
        reconcile_payment_lifecycle(multi_capture_payment_events)


def test_clearing_cannot_have_multiple_settlements(
    multi_capture_payment_events,
):
    multi_capture_payment_events[6]["payload"]["clearing_id"] = (
        "clearing-multi-001"
    )

    with pytest.raises(
        ValueError,
        match="multiple settlements",
    ):
        reconcile_payment_lifecycle(multi_capture_payment_events)


def test_missing_multi_capture_clearing_is_rejected(
    multi_capture_payment_events,
):
    del multi_capture_payment_events[4]

    with pytest.raises(
        ValueError,
        match="exactly one clearing",
    ):
        reconcile_payment_lifecycle(multi_capture_payment_events)


def test_multi_capture_clearing_amount_mismatch_is_rejected(
    multi_capture_payment_events,
):
    multi_capture_payment_events[4]["payload"]["clearing_amount"] = (
        "70.00"
    )

    with pytest.raises(
        ValueError,
        match="amounts do not reconcile",
    ):
        reconcile_payment_lifecycle(multi_capture_payment_events)
