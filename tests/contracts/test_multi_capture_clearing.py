import pytest

from simulation.clearing.engine import clear_captures


def make_capture(
    capture_id,
    amount,
    sequence,
    timestamp,
):
    return {
        "event_id": f"event-{capture_id}",
        "transaction_id": "txn-001",
        "correlation_id": "corr-001",
        "event_type": "CAPTURE_COMPLETED",
        "event_timestamp": timestamp,
        "event_sequence": sequence,
        "schema_version": "1.0",
        "source_system": "payment_switch",
        "payload": {
            "capture_id": capture_id,
            "authorization_id": "auth-001",
            "capture_amount": amount,
            "currency_code": "USD",
            "capture_status": "COMPLETED",
        },
    }


@pytest.fixture
def capture_events():
    return [
        make_capture(
            "capture-001",
            "50.00",
            2,
            "2026-12-01T10:00:00.002000+00:00",
        ),
        make_capture(
            "capture-002",
            "75.50",
            3,
            "2026-12-01T10:00:00.003000+00:00",
        ),
    ]


def test_clears_multiple_captures(capture_events):
    clearing_events = clear_captures(capture_events)

    assert len(clearing_events) == 2

    assert [
        event["payload"]["capture_id"]
        for event in clearing_events
    ] == ["capture-001", "capture-002"]

    assert [
        event["payload"]["clearing_amount"]
        for event in clearing_events
    ] == ["50.00", "75.50"]


def test_clearing_sequences_follow_all_capture_sequences(capture_events):
    clearing_events = clear_captures(capture_events)

    assert [
        event["event_sequence"]
        for event in clearing_events
    ] == [4, 5]


def test_clearing_timestamps_are_after_captures(capture_events):
    clearing_events = clear_captures(capture_events)

    assert (
        clearing_events[0]["event_timestamp"]
        > capture_events[-1]["event_timestamp"]
    )

    assert (
        clearing_events[1]["event_timestamp"]
        > clearing_events[0]["event_timestamp"]
    )


def test_clearing_events_preserve_transaction_references(capture_events):
    clearing_events = clear_captures(capture_events)

    for event in clearing_events:
        assert event["transaction_id"] == "txn-001"
        assert event["correlation_id"] == "corr-001"
        assert event["event_type"] == "CLEARING_ACCEPTED"
        assert event["payload"]["clearing_status"] == "ACCEPTED"
        assert event["payload"]["currency_code"] == "USD"


def test_clearing_event_ids_are_deterministic(capture_events):
    first = clear_captures(capture_events)
    second = clear_captures(capture_events)

    assert [
        event["event_id"] for event in first
    ] == [
        event["event_id"] for event in second
    ]


def test_rejects_captures_from_different_transactions(capture_events):
    capture_events[1]["transaction_id"] = "txn-002"

    with pytest.raises(ValueError, match="same transaction"):
        clear_captures(capture_events)


def test_rejects_duplicate_capture_ids(capture_events):
    capture_events[1]["payload"]["capture_id"] = "capture-001"

    with pytest.raises(ValueError, match="Duplicate capture_id"):
        clear_captures(capture_events)


def test_rejects_non_contiguous_capture_sequences(capture_events):
    capture_events[1]["event_sequence"] = 5

    with pytest.raises(ValueError, match="contiguous"):
        clear_captures(capture_events)


def test_rejects_mixed_currencies(capture_events):
    capture_events[1]["payload"]["currency_code"] = "EUR"

    with pytest.raises(ValueError, match="same currency"):
        clear_captures(capture_events)


def test_rejects_incomplete_capture(capture_events):
    capture_events[1]["payload"]["capture_status"] = "PENDING"

    with pytest.raises(ValueError, match="completed captures"):
        clear_captures(capture_events)


def test_rejects_empty_capture_list():
    with pytest.raises(ValueError, match="non-empty list"):
        clear_captures([])