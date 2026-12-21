"""Lifecycle support for events that precede the authorization decision.

These tests use hand-built authentication events. The authentication engine
itself is implemented in a later step; here we only verify that the lifecycle,
reconciliation and authorization code can carry such events correctly.
"""
from copy import deepcopy

import pytest

from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.clearing.engine import clear_capture
from simulation.settlement.engine import settle_clearing
from simulation.transactions.lifecycle import validate_transaction_lifecycle
from simulation.transactions.reconciliation import (
    reconcile_payment_lifecycle,
)


@pytest.fixture
def transaction():
    return {
        "transaction_id": "txn-preauth-001",
        "issuer_id": "iss-001",
        "amount_minor": 12550,
        "currency_code": "USD",
        "currency_exponent": 2,
        "is_cross_border": False,
        "transaction_status": "PENDING_AUTHORIZATION",
        "transaction_timestamp": "2026-12-19T10:00:00+00:00",
    }


def auth_event(transaction, sequence, event_type, timestamp):
    return {
        "event_id": f"evt-{transaction['transaction_id']}-{sequence}",
        "transaction_id": transaction["transaction_id"],
        "correlation_id": f"corr-{transaction['transaction_id']}",
        "event_type": event_type,
        "event_timestamp": timestamp,
        "event_sequence": sequence,
        "schema_version": "1.0",
        "source_system": "authentication_service",
        "payload": {"authentication_id": f"authn-{transaction['transaction_id']}"},
    }


def challenge_events(transaction, outcome="AUTHENTICATION_SUCCEEDED"):
    return [
        auth_event(
            transaction, 1, "AUTHENTICATION_CHALLENGE_REQUESTED",
            "2026-12-19T10:00:00.001000+00:00",
        ),
        auth_event(
            transaction, 2, outcome,
            "2026-12-19T10:00:00.002000+00:00",
        ),
    ]


def test_authorization_follows_pre_authorization_events(transaction):
    pre = challenge_events(transaction)

    authorization = authorize_transaction(
        transaction, pre_authorization_events=pre
    )

    assert authorization["event_sequence"] == 3
    assert authorization["event_timestamp"] > pre[-1]["event_timestamp"]
    assert authorization["event_type"] == "AUTHORIZATION_APPROVED"


def test_authorization_without_pre_events_is_unchanged(transaction):
    assert authorize_transaction(transaction)["event_sequence"] == 1
    assert (
        authorize_transaction(transaction, pre_authorization_events=[])[
            "event_sequence"
        ]
        == 1
    )


def test_challenged_payment_completes_full_lifecycle(transaction):
    pre = challenge_events(transaction)
    authorization = authorize_transaction(
        transaction, pre_authorization_events=pre
    )
    capture = capture_transaction(transaction, authorization)
    clearing = clear_capture(capture)
    settlement = settle_clearing(clearing)

    events = [*pre, authorization, capture, clearing, settlement]

    validate_transaction_lifecycle(events)
    result = reconcile_payment_lifecycle(events)

    assert result["outcome"] == "SETTLED"
    assert result["event_count"] == 6
    assert result["amount"] == "125.50"
    assert [e["event_sequence"] for e in events] == [1, 2, 3, 4, 5, 6]


def test_challenged_payment_handles_out_of_order_events(transaction):
    pre = challenge_events(transaction)
    authorization = authorize_transaction(
        transaction, pre_authorization_events=pre
    )
    capture = capture_transaction(transaction, authorization)
    clearing = clear_capture(capture)
    settlement = settle_clearing(clearing)

    events = list(reversed([*pre, authorization, capture, clearing, settlement]))

    validate_transaction_lifecycle(events)
    assert reconcile_payment_lifecycle(events)["outcome"] == "SETTLED"


def test_failed_challenge_followed_by_decline(transaction):
    pre = challenge_events(transaction, "AUTHENTICATION_FAILED")
    transaction["amount_minor"] = 6_000_000  # above issuer limit

    authorization = authorize_transaction(
        transaction, pre_authorization_events=pre
    )

    assert authorization["event_type"] == "AUTHORIZATION_DECLINED"

    events = [*pre, authorization]
    validate_transaction_lifecycle(events)

    result = reconcile_payment_lifecycle(events)
    assert result["outcome"] == "DECLINED"
    assert result["event_count"] == 3


def test_pre_authorization_event_after_authorization_is_rejected(transaction):
    authorization = authorize_transaction(transaction)
    late_challenge = auth_event(
        transaction, 2, "AUTHENTICATION_SUCCEEDED",
        "2026-12-19T10:00:01+00:00",
    )

    with pytest.raises(ValueError, match="cannot follow the authorization"):
        validate_transaction_lifecycle([authorization, late_challenge])


def test_pre_authorization_events_alone_are_rejected(transaction):
    with pytest.raises(ValueError, match="must start with authorization"):
        validate_transaction_lifecycle(challenge_events(transaction))


def test_decline_cannot_have_subsequent_events_after_challenge(transaction):
    pre = challenge_events(transaction, "AUTHENTICATION_FAILED")
    transaction["amount_minor"] = 6_000_000
    declined = authorize_transaction(
        transaction, pre_authorization_events=pre
    )

    approved_tx = {**transaction, "amount_minor": 12550}
    approved = authorize_transaction(approved_tx)
    capture = deepcopy(capture_transaction(approved_tx, approved))
    capture["event_sequence"] = 4

    with pytest.raises(ValueError, match="Invalid transition"):
        validate_transaction_lifecycle([*pre, declined, capture])


def test_authorization_rejects_non_pre_authorization_events(transaction):
    authorization = authorize_transaction(transaction)

    with pytest.raises(ValueError, match="Only pre-authorization events"):
        authorize_transaction(
            transaction, pre_authorization_events=[authorization]
        )


def test_authorization_rejects_events_from_another_transaction(transaction):
    pre = challenge_events(transaction)
    pre[0]["transaction_id"] = "txn-other"

    with pytest.raises(ValueError, match="another transaction"):
        authorize_transaction(transaction, pre_authorization_events=pre)


def test_authorization_rejects_non_contiguous_pre_event_sequences(transaction):
    pre = challenge_events(transaction)
    pre[1]["event_sequence"] = 5

    with pytest.raises(ValueError, match="start at 1"):
        authorize_transaction(transaction, pre_authorization_events=pre)
