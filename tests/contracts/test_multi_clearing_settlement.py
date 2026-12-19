
import pytest

from simulation.settlement.engine import settle_clearings


def make_clearing(
    clearing_id,
    capture_id,
    amount,
    sequence,
    timestamp,
):
    return {
        "event_id": f"event-{clearing_id}",
        "transaction_id": "txn-001",
        "correlation_id": "corr-001",
        "event_type": "CLEARING_ACCEPTED",
        "event_timestamp": timestamp,
        "event_sequence": sequence,
        "schema_version": "1.0",
        "source_system": "clearing_service",
        "payload": {
            "clearing_id": clearing_id,
            "capture_id": capture_id,
            "clearing_amount": amount,
            "currency_code": "USD",
            "clearing_status": "ACCEPTED",
        },
    }


@pytest.fixture
def clearing_events():
    return [
        make_clearing(
            "clearing-001",
            "capture-001",
            "50.00",
            4,
            "2026-12-01T10:00:00.004000+00:00",
        ),
        make_clearing(
            "clearing-002",
            "capture-002",
            "75.50",
            5,
            "2026-12-01T10:00:00.005000+00:00",
        ),
    ]


def test_settles_multiple_clearings(clearing_events):
    events = settle_clearings(clearing_events)

    assert len(events) == 2

    assert [
        event["payload"]["clearing_id"]
        for event in events
    ] == ["clearing-001", "clearing-002"]

    assert [
        event["payload"]["settlement_amount"]
        for event in events
    ] == ["50.00", "75.50"]


def test_settlement_sequences_follow_all_clearing_sequences(
    clearing_events,
):
    events = settle_clearings(clearing_events)

    assert [
        event["event_sequence"] for event in events
    ] == [6, 7]


def test_settlement_timestamps_follow_all_clearings(clearing_events):
    events = settle_clearings(clearing_events)

    assert (
        events[0]["event_timestamp"]
        > clearing_events[-1]["event_timestamp"]
    )

    assert (
        events[1]["event_timestamp"]
        > events[0]["event_timestamp"]
    )


def test_settlement_preserves_transaction_references(clearing_events):
    events = settle_clearings(clearing_events)

    for event in events:
        assert event["transaction_id"] == "txn-001"
        assert event["correlation_id"] == "corr-001"
        assert event["event_type"] == "SETTLEMENT_COMPLETED"
        assert event["source_system"] == "settlement_service"
        assert event["payload"]["settlement_status"] == "COMPLETED"
        assert event["payload"]["settlement_currency"] == "USD"


def test_settlement_timestamp_matches_event_timestamp(clearing_events):
    events = settle_clearings(clearing_events)

    for event in events:
        assert (
            event["payload"]["settlement_timestamp"]
            == event["event_timestamp"]
        )


def test_settlement_event_ids_are_deterministic(clearing_events):
    first = settle_clearings(clearing_events)
    second = settle_clearings(clearing_events)

    assert [
        event["event_id"] for event in first
    ] == [
        event["event_id"] for event in second
    ]


def test_rejects_clearings_from_different_transactions(clearing_events):
    clearing_events[1]["transaction_id"] = "txn-002"

    with pytest.raises(ValueError, match="same transaction"):
        settle_clearings(clearing_events)


def test_rejects_duplicate_clearing_ids(clearing_events):
    clearing_events[1]["payload"]["clearing_id"] = "clearing-001"

    with pytest.raises(ValueError, match="Duplicate clearing_id"):
        settle_clearings(clearing_events)


def test_rejects_non_contiguous_clearing_sequences(clearing_events):
    clearing_events[1]["event_sequence"] = 7

    with pytest.raises(ValueError, match="contiguous"):
        settle_clearings(clearing_events)


def test_rejects_mixed_currencies(clearing_events):
    clearing_events[1]["payload"]["currency_code"] = "EUR"

    with pytest.raises(ValueError, match="same currency"):
        settle_clearings(clearing_events)


def test_rejects_unaccepted_clearing(clearing_events):
    clearing_events[1]["payload"]["clearing_status"] = "PENDING"

    with pytest.raises(ValueError, match="accepted clearing events"):
        settle_clearings(clearing_events)


def test_rejects_invalid_clearing_amount(clearing_events):
    clearing_events[1]["payload"]["clearing_amount"] = "-10.00"

    with pytest.raises(ValueError, match="must be positive"):
        settle_clearings(clearing_events)


def test_rejects_empty_clearing_list():
    with pytest.raises(ValueError, match="non-empty list"):
        settle_clearings([])
