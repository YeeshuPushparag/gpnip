import json
from datetime import datetime, timedelta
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
from simulation.transactions.timing import (
    DEFAULT_TIMING,
    NO_DELAY_TIMING,
    STAGES,
    LifecycleTiming,
    sample_delay,
    sample_lifecycle_delays,
)

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "schemas" / "events" / "payment-event.schema.json"
)


@pytest.fixture
def transaction():
    return {
        "transaction_id": "txn-timing-001",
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


def ts(event):
    return datetime.fromisoformat(event["event_timestamp"])


def test_delays_are_deterministic():
    assert sample_lifecycle_delays("txn-1", seed=7) == sample_lifecycle_delays(
        "txn-1", seed=7
    )


def test_delays_vary_by_transaction_and_seed():
    first = sample_lifecycle_delays("txn-1", seed=7)

    assert first != sample_lifecycle_delays("txn-2", seed=7)
    assert first != sample_lifecycle_delays("txn-1", seed=8)


def test_delays_stay_within_configured_ranges():
    for index in range(200):
        delays = sample_lifecycle_delays(f"txn-{index}", seed=1)

        for stage in STAGES:
            low, high = DEFAULT_TIMING.range_for(stage)
            assert low <= delays[stage] <= high


def test_no_delay_timing_produces_zero_delays():
    delays = sample_lifecycle_delays("txn-1", timing=NO_DELAY_TIMING)

    assert all(delay == timedelta(0) for delay in delays.values())


def test_invalid_timing_configuration_is_rejected():
    with pytest.raises(ValueError, match="cannot be negative"):
        LifecycleTiming(capture_delay=(timedelta(-1), timedelta(1)))

    with pytest.raises(ValueError, match="cannot be less"):
        LifecycleTiming(
            settlement_delay=(timedelta(days=2), timedelta(days=1))
        )

    with pytest.raises(ValueError, match="tuple of timedeltas"):
        LifecycleTiming(clearing_delay=(1, 2))


def test_unknown_stage_and_empty_id_are_rejected():
    with pytest.raises(ValueError, match="Unknown lifecycle stage"):
        sample_delay("txn-1", "chargeback")

    with pytest.raises(ValueError, match="non-empty"):
        sample_delay("", "capture")


def test_delayed_single_capture_flow_is_valid(transaction, validator):
    delays = sample_lifecycle_delays(transaction["transaction_id"], seed=3)

    authorization = authorize_transaction(transaction)
    capture = capture_transaction(
        transaction, authorization, delay=delays["capture"]
    )
    clearing = clear_capture(capture, delay=delays["clearing"])
    settlement = settle_clearing(clearing, delay=delays["settlement"])

    events = [authorization, capture, clearing, settlement]

    for event in events:
        assert not list(validator.iter_errors(event))

    validate_transaction_lifecycle(events)
    result = reconcile_payment_lifecycle(events)

    assert result["outcome"] == "SETTLED"
    assert result["amount"] == "125.50"

    assert ts(capture) - ts(authorization) >= delays["capture"]
    assert ts(clearing) - ts(capture) >= delays["clearing"]
    assert ts(settlement) - ts(clearing) >= delays["settlement"]

    # Settlement lands days after authorization, not milliseconds.
    assert ts(settlement) - ts(authorization) >= timedelta(days=1)


def test_settlement_payload_timestamp_matches_event_timestamp(transaction):
    authorization = authorize_transaction(transaction)
    capture = capture_transaction(transaction, authorization)
    clearing = clear_capture(capture, delay=timedelta(hours=5))
    settlement = settle_clearing(clearing, delay=timedelta(days=2))

    assert (
        settlement["payload"]["settlement_timestamp"]
        == settlement["event_timestamp"]
    )


def test_delayed_multi_capture_flow_reconciles(transaction, validator):
    delays = sample_lifecycle_delays(transaction["transaction_id"], seed=4)

    authorization = authorize_transaction(transaction)
    first = capture_transaction(
        transaction, authorization,
        capture_amount_minor=5000, delay=timedelta(minutes=10),
    )
    second = capture_transaction(
        transaction, authorization,
        capture_amount_minor=7550,
        previous_capture_events=[first],
        delay=timedelta(hours=3),
    )

    clearings = clear_captures([first, second], delay=delays["clearing"])
    settlements = settle_clearings(clearings, delay=delays["settlement"])

    events = [authorization, first, second, *clearings, *settlements]

    for event in events:
        assert not list(validator.iter_errors(event))

    assert ts(second) - ts(first) >= timedelta(hours=3)

    validate_transaction_lifecycle(list(reversed(events)))
    result = reconcile_payment_lifecycle(list(reversed(events)))

    assert result["outcome"] == "SETTLED"
    assert result["event_count"] == 7
    assert result["amount"] == "125.50"


def test_default_behaviour_without_delay_is_unchanged(transaction):
    authorization = authorize_transaction(transaction)
    capture = capture_transaction(transaction, authorization)
    clearing = clear_capture(capture)
    settlement = settle_clearing(clearing)

    assert ts(capture) - ts(authorization) == timedelta(milliseconds=1)
    assert ts(clearing) - ts(capture) == timedelta(milliseconds=1)
    assert ts(settlement) - ts(clearing) == timedelta(milliseconds=1)


def test_negative_or_non_timedelta_delay_is_rejected(transaction):
    authorization = authorize_transaction(transaction)
    capture = capture_transaction(transaction, authorization)
    clearing = clear_capture(capture)

    with pytest.raises(ValueError, match="cannot be negative"):
        capture_transaction(
            transaction, authorization, delay=timedelta(seconds=-1)
        )

    with pytest.raises(ValueError, match="cannot be negative"):
        clear_capture(capture, delay=timedelta(seconds=-1))

    with pytest.raises(ValueError, match="cannot be negative"):
        settle_clearing(clearing, delay=timedelta(seconds=-1))

    with pytest.raises(ValueError, match="must be a timedelta"):
        capture_transaction(transaction, authorization, delay=5)

    with pytest.raises(ValueError, match="must be a timedelta"):
        clear_capture(capture, delay=5)

    with pytest.raises(ValueError, match="must be a timedelta"):
        settle_clearing(clearing, delay=5)
