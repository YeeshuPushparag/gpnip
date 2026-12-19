
import json
from copy import deepcopy
from pathlib import Path

import pytest

from simulation.transactions.lifecycle import (
    validate_transaction_lifecycle,
)


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_PATH = ROOT / "schemas/events/payment-events.example.json"


def load_events():
    with EXAMPLES_PATH.open(encoding="utf-8") as file:
        return json.load(file)


def make_multi_capture_events():
    """Build a valid two-capture lifecycle for validator tests."""
    transaction_id = "txn-multi-001"
    correlation_id = "corr-multi-001"

    return [
        {
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_sequence": 1,
            "event_type": "AUTHORIZATION_APPROVED",
            "payload": {
                "authorization_id": "auth-multi-001",
                "authorization_status": "APPROVED",
            },
        },
        {
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_sequence": 2,
            "event_type": "CAPTURE_COMPLETED",
            "payload": {
                "capture_id": "capture-001",
                "authorization_id": "auth-multi-001",
            },
        },
        {
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_sequence": 3,
            "event_type": "CAPTURE_COMPLETED",
            "payload": {
                "capture_id": "capture-002",
                "authorization_id": "auth-multi-001",
            },
        },
        {
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_sequence": 4,
            "event_type": "CLEARING_ACCEPTED",
            "payload": {
                "clearing_id": "clearing-001",
                "capture_id": "capture-001",
            },
        },
        {
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_sequence": 5,
            "event_type": "CLEARING_ACCEPTED",
            "payload": {
                "clearing_id": "clearing-002",
                "capture_id": "capture-002",
            },
        },
        {
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_sequence": 6,
            "event_type": "SETTLEMENT_COMPLETED",
            "payload": {
                "settlement_id": "settlement-001",
                "clearing_id": "clearing-001",
            },
        },
        {
            "transaction_id": transaction_id,
            "correlation_id": correlation_id,
            "event_sequence": 7,
            "event_type": "SETTLEMENT_COMPLETED",
            "payload": {
                "settlement_id": "settlement-002",
                "clearing_id": "clearing-002",
            },
        },
    ]


def test_valid_payment_lifecycle():
    events = load_events()
    validate_transaction_lifecycle(events)


def test_declined_transaction_cannot_be_captured():
    events = load_events()

    declined = next(
        event
        for event in events
        if event["event_type"] == "AUTHORIZATION_DECLINED"
    )

    capture = deepcopy(
        next(
            event
            for event in events
            if event["event_type"] == "CAPTURE_COMPLETED"
        )
    )

    capture["transaction_id"] = declined["transaction_id"]
    capture["correlation_id"] = declined["correlation_id"]
    capture["event_sequence"] = 2

    with pytest.raises(ValueError, match="Invalid transition"):
        validate_transaction_lifecycle([declined, capture])


def test_capture_cannot_exist_without_authorization():
    events = load_events()

    capture = next(
        event
        for event in events
        if event["event_type"] == "CAPTURE_COMPLETED"
    )

    with pytest.raises(ValueError, match="must start with authorization"):
        validate_transaction_lifecycle([capture])


def test_capture_must_reference_correct_authorization():
    events = load_events()

    transaction_events = [
        deepcopy(event)
        for event in events
        if event["transaction_id"] == "txn-100001"
    ]

    capture = next(
        event
        for event in transaction_events
        if event["event_type"] == "CAPTURE_COMPLETED"
    )

    capture["payload"]["authorization_id"] = "auth-wrong"

    with pytest.raises(ValueError, match="wrong authorization"):
        validate_transaction_lifecycle(transaction_events)


def test_out_of_order_arrival_is_handled():
    events = load_events()
    validate_transaction_lifecycle(list(reversed(events)))


def test_duplicate_sequence_is_rejected():
    events = load_events()

    transaction_events = [
        deepcopy(event)
        for event in events
        if event["transaction_id"] == "txn-100001"
    ]

    transaction_events[1]["event_sequence"] = 1

    with pytest.raises(ValueError, match="Duplicate event sequence"):
        validate_transaction_lifecycle(transaction_events)


def test_multiple_captures_clearings_and_settlements_are_valid():
    events = make_multi_capture_events()

    validate_transaction_lifecycle(events)


def test_multiple_capture_lifecycle_handles_out_of_order_arrival():
    events = make_multi_capture_events()

    validate_transaction_lifecycle(list(reversed(events)))


def test_second_capture_must_reference_same_authorization():
    events = make_multi_capture_events()

    events[2]["payload"]["authorization_id"] = "auth-wrong"

    with pytest.raises(ValueError, match="wrong authorization"):
        validate_transaction_lifecycle(events)


def test_each_clearing_must_reference_its_own_capture():
    events = make_multi_capture_events()

    events[4]["payload"]["capture_id"] = "capture-001"

    with pytest.raises(ValueError, match="Multiple clearing records"):
        validate_transaction_lifecycle(events)


def test_settlement_must_reference_existing_clearing():
    events = make_multi_capture_events()

    events[6]["payload"]["clearing_id"] = "clearing-unknown"

    with pytest.raises(ValueError, match="wrong clearing record"):
        validate_transaction_lifecycle(events)


def test_duplicate_capture_id_is_rejected():
    events = make_multi_capture_events()

    events[2]["payload"]["capture_id"] = "capture-001"

    with pytest.raises(ValueError, match="Duplicate capture ID"):
        validate_transaction_lifecycle(events)


def test_duplicate_clearing_id_is_rejected():
    events = make_multi_capture_events()

    events[4]["payload"]["clearing_id"] = "clearing-001"

    with pytest.raises(ValueError, match="Duplicate clearing ID"):
        validate_transaction_lifecycle(events)


def test_multiple_settlements_for_same_clearing_are_rejected():
    events = make_multi_capture_events()

    events[6]["payload"]["clearing_id"] = "clearing-001"

    with pytest.raises(ValueError, match="Multiple settlements"):
        validate_transaction_lifecycle(events)


def test_clearing_cannot_precede_capture():
    events = make_multi_capture_events()

    events[3]["event_sequence"] = 1
    events[0]["event_sequence"] = 4

    with pytest.raises(ValueError, match="must start with authorization"):
        validate_transaction_lifecycle(events)
