from datetime import datetime, timezone

import pytest

from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.cards.generator import generate_cards
from simulation.customers.generator import generate_customers
from simulation.merchants.generator import generate_merchants
from simulation.merchants.terminals import generate_merchant_terminals
from simulation.reversals.engine import reconcile_reversals
from simulation.reversals.generator import generate_reversals
from simulation.transactions.generator import generate_transactions
from simulation.transactions.lifecycle import validate_transaction_lifecycle
from simulation.transactions.timing import NO_DELAY_TIMING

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

    uncaptured, partial, full, declined = [], [], [], []

    for index, transaction in enumerate(transactions):
        authorization = authorize_transaction(transaction)

        if authorization["event_type"] != "AUTHORIZATION_APPROVED":
            declined.append([authorization])
        elif index % 3 == 0:
            uncaptured.append([authorization])
        elif index % 3 == 1 and transaction["amount_minor"] > 1:
            partial.append(
                [
                    authorization,
                    capture_transaction(
                        transaction,
                        authorization,
                        capture_amount_minor=transaction["amount_minor"] // 2,
                    ),
                ]
            )
        else:
            full.append(
                [authorization, capture_transaction(transaction, authorization)]
            )

    return uncaptured, partial, full, declined


def group(events):
    grouped = {}

    for event in events:
        grouped.setdefault(
            event["payload"]["original_transaction_id"], []
        ).append(event)

    return grouped


def all_payments(payments):
    return [p for bucket in payments for p in bucket]


def test_generation_is_reproducible(payments):
    batch = all_payments(payments)

    assert generate_reversals(batch, seed=1) == generate_reversals(batch, seed=1)
    assert generate_reversals(
        batch, seed=1, cancel_probability=0.5
    ) != generate_reversals(batch, seed=2, cancel_probability=0.5)


def test_cancellation_rate_is_close_to_the_configured_probability(payments):
    uncaptured, *_ = payments

    reversals = generate_reversals(uncaptured, seed=3, cancel_probability=0.2)

    assert 0.14 < len(group(reversals)) / len(uncaptured) < 0.26


def test_every_generated_reversal_reconciles(payments):
    batch = all_payments(payments)
    by_id = {p[0]["transaction_id"]: p for p in batch}

    reversals = generate_reversals(
        batch,
        seed=4,
        cancel_probability=0.5,
        release_probability=0.5,
        partial_probability=0.7,
    )

    grouped = group(reversals)
    assert grouped

    for original_id, events in grouped.items():
        assert reconcile_reversals(by_id[original_id], events)["reconciled"]
        validate_transaction_lifecycle([*by_id[original_id], *events])


def test_fully_captured_and_declined_payments_are_never_reversed(payments):
    _, _, full, declined = payments

    reversals = generate_reversals(
        [*full, *declined],
        seed=5,
        cancel_probability=1.0,
        release_probability=1.0,
    )

    assert reversals == []


def test_probability_one_reverses_every_reversible_payment_in_full(payments):
    uncaptured, partial, *_ = payments

    reversals = generate_reversals(
        [*uncaptured, *partial],
        seed=6,
        cancel_probability=1.0,
        release_probability=1.0,
        partial_probability=0.0,
    )

    grouped = group(reversals)
    assert len(grouped) == len(uncaptured) + len(partial)

    for payment in [*uncaptured, *partial]:
        original_id = payment[0]["transaction_id"]
        result = reconcile_reversals(payment, grouped[original_id])
        assert result["authorization_closed"] is True


def test_reasons_follow_the_payment_state(payments):
    uncaptured, partial, *_ = payments

    cancel = generate_reversals(
        uncaptured, seed=7, cancel_probability=1.0, release_probability=0.0
    )
    release = generate_reversals(
        partial, seed=7, cancel_probability=0.0, release_probability=1.0
    )

    assert {e["payload"]["reversal_reason"] for e in release} == {
        "ORDER_PARTIALLY_FULFILLED"
    }
    assert "ORDER_PARTIALLY_FULFILLED" not in {
        e["payload"]["reversal_reason"] for e in cancel
    }
    assert len({e["payload"]["reversal_reason"] for e in cancel}) > 1


def test_partial_probability_one_never_releases_everything(payments):
    uncaptured, *_ = payments

    reversals = generate_reversals(
        uncaptured,
        seed=8,
        cancel_probability=1.0,
        partial_probability=1.0,
    )
    by_id = {p[0]["transaction_id"]: p for p in uncaptured}

    for original_id, events in group(reversals).items():
        result = reconcile_reversals(by_id[original_id], events)
        if result["authorized_amount"] != "0.01":
            assert result["authorization_closed"] is False


def test_ids_are_unique(payments):
    batch = all_payments(payments)

    reversals = generate_reversals(
        batch, seed=9, cancel_probability=1.0, release_probability=1.0
    )

    assert len({e["event_id"] for e in reversals}) == len(reversals)
    pairs = {(e["transaction_id"], e["event_sequence"]) for e in reversals}
    assert len(pairs) == len(reversals)


def test_no_delay_timing_is_accepted(payments):
    uncaptured, *_ = payments

    reversals = generate_reversals(
        uncaptured, seed=10, cancel_probability=1.0, timing=NO_DELAY_TIMING
    )

    assert reversals


@pytest.mark.parametrize(
    "name",
    ["cancel_probability", "release_probability", "partial_probability"],
)
@pytest.mark.parametrize("value", [-0.1, 1.1, "0.5", True, None])
def test_invalid_probabilities_are_rejected(payments, name, value):
    with pytest.raises(ValueError, match="between 0 and 1"):
        generate_reversals(all_payments(payments), **{name: value})


def test_invalid_payments_are_rejected():
    with pytest.raises(ValueError, match="list of event lists"):
        generate_reversals("nope")

    with pytest.raises(ValueError, match="non-empty event list"):
        generate_reversals([[]])
