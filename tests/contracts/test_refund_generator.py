from datetime import datetime, timezone

import pytest

from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.cards.generator import generate_cards
from simulation.customers.generator import generate_customers
from simulation.merchants.generator import generate_merchants
from simulation.merchants.terminals import generate_merchant_terminals
from simulation.refunds.engine import reconcile_refunds
from simulation.refunds.generator import generate_refunds
from simulation.transactions.generator import generate_transactions
from simulation.transactions.lifecycle import validate_transaction_lifecycle
from simulation.transactions.timing import (
    NO_DELAY_TIMING,
    LifecycleTiming,
    sample_delay,
)

AS_OF = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def payments():
    customers = generate_customers(300, seed=1, as_of=AS_OF)
    cards = generate_cards(450, customers, seed=2, as_of=AS_OF)
    merchants = generate_merchants(100, seed=3)
    terminals = generate_merchant_terminals(merchants, seed=4)
    transactions = generate_transactions(
        3000, customers, cards, merchants, terminals, seed=5, as_of=AS_OF
    )

    result = []
    declined = []

    for transaction in transactions:
        authorization = authorize_transaction(transaction)

        if authorization["event_type"] == "AUTHORIZATION_APPROVED":
            result.append(
                [authorization, capture_transaction(transaction, authorization)]
            )
        else:
            declined.append([authorization])

    return result, declined


def group_by_original(refund_events):
    grouped = {}

    for event in refund_events:
        grouped.setdefault(
            event["payload"]["original_transaction_id"], []
        ).append(event)

    return grouped


def test_generation_is_reproducible(payments):
    approved, _ = payments

    assert generate_refunds(approved, seed=1) == generate_refunds(
        approved, seed=1
    )
    assert generate_refunds(approved, seed=1) != generate_refunds(
        approved, seed=2
    )


def test_refund_rate_is_close_to_the_configured_probability(payments):
    approved, _ = payments

    refunds = generate_refunds(approved, seed=3, refund_probability=0.1)
    refunded = len(group_by_original(refunds))

    assert 0.06 < refunded / len(approved) < 0.14


def test_every_generated_refund_reconciles(payments):
    approved, _ = payments
    by_id = {p[0]["transaction_id"]: p for p in approved}

    refunds = generate_refunds(
        approved,
        seed=4,
        refund_probability=0.3,
        partial_probability=0.8,
        second_refund_probability=0.7,
        failure_probability=0.1,
    )

    grouped = group_by_original(refunds)
    assert grouped

    for original_id, events in grouped.items():
        result = reconcile_refunds(by_id[original_id], events)
        assert result["reconciled"] is True

        validate_transaction_lifecycle([*by_id[original_id], *events])


def test_all_refund_transaction_ids_and_event_ids_are_unique(payments):
    approved, _ = payments
    refunds = generate_refunds(
        approved, seed=5, refund_probability=0.5,
        partial_probability=0.9, second_refund_probability=0.9,
    )

    assert len({e["event_id"] for e in refunds}) == len(refunds)

    pairs = {(e["transaction_id"], e["event_sequence"]) for e in refunds}
    assert len(pairs) == len(refunds)


def test_declined_payments_are_never_refunded(payments):
    approved, declined = payments

    refunds = generate_refunds(
        [*approved, *declined], seed=6, refund_probability=1.0
    )

    declined_ids = {d[0]["transaction_id"] for d in declined}
    refunded_ids = {
        e["payload"]["original_transaction_id"] for e in refunds
    }

    assert declined_ids
    assert not (declined_ids & refunded_ids)


def test_probability_one_refunds_every_refundable_payment(payments):
    approved, _ = payments

    refunds = generate_refunds(
        approved, seed=7, refund_probability=1.0,
        partial_probability=0.0, failure_probability=0.0,
    )

    assert len(group_by_original(refunds)) == len(approved)
    assert {e["event_type"] for e in refunds} == {
        "REFUND_REQUESTED", "REFUND_COMPLETED",
    }


def test_probability_zero_generates_nothing(payments):
    approved, _ = payments

    assert generate_refunds(approved, seed=8, refund_probability=0.0) == []


def test_failures_and_partial_refunds_occur(payments):
    approved, _ = payments

    refunds = generate_refunds(
        approved, seed=9, refund_probability=0.5,
        partial_probability=0.5, failure_probability=0.2,
    )

    types = {e["event_type"] for e in refunds}
    assert "REFUND_FAILED" in types

    numbers = {e["transaction_id"][-3:] for e in refunds}
    assert "002" in numbers  # a second refund happened


def test_refund_delay_follows_timing_configuration(payments):
    approved, _ = payments

    refunds = generate_refunds(
        approved[:50], seed=10, refund_probability=1.0, timing=NO_DELAY_TIMING
    )
    delayed = generate_refunds(approved[:50], seed=10, refund_probability=1.0)

    first = lambda events: min(  # noqa: E731
        e["event_timestamp"] for e in events if e["event_sequence"] == 1
    )

    assert first(delayed) > first(refunds)


def test_refund_stage_delay_is_sampled_in_range():
    timing = LifecycleTiming()
    low, high = timing.refund_delay

    for index in range(100):
        assert low <= sample_delay(f"txn-{index}", "refund", 1, timing) <= high


@pytest.mark.parametrize(
    "name",
    [
        "refund_probability",
        "partial_probability",
        "second_refund_probability",
        "failure_probability",
    ],
)
@pytest.mark.parametrize("value", [-0.1, 1.1, "0.5", True])
def test_invalid_probabilities_are_rejected(payments, name, value):
    approved, _ = payments

    with pytest.raises(ValueError, match=name):
        generate_refunds(approved[:1], **{name: value})


def test_invalid_payments_are_rejected():
    with pytest.raises(ValueError, match="list of event lists"):
        generate_refunds("nope")

    with pytest.raises(ValueError, match="non-empty event list"):
        generate_refunds([[]])
