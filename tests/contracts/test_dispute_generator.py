from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.cards.generator import generate_cards
from simulation.customers.generator import generate_customers
from simulation.disputes.engine import reconcile_disputes
from simulation.disputes.generator import generate_disputes
from simulation.merchants.generator import generate_merchants
from simulation.merchants.terminals import generate_merchant_terminals
from simulation.refunds.generator import generate_refunds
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

    captured, uncaptured, declined = [], [], []

    for index, transaction in enumerate(transactions):
        authorization = authorize_transaction(transaction)

        if authorization["event_type"] != "AUTHORIZATION_APPROVED":
            declined.append([authorization])
        elif index % 5 == 0:
            uncaptured.append([authorization])
        else:
            captured.append(
                [authorization, capture_transaction(transaction, authorization)]
            )

    return captured, uncaptured, declined


def group(events):
    grouped = {}

    for event in events:
        grouped.setdefault(
            event["payload"]["original_transaction_id"], []
        ).append(event)

    return grouped


def final_statuses(events):
    final = {}

    for event in events:
        final[event["transaction_id"]] = event["payload"]["dispute_status"]

    return final


def test_generation_is_reproducible(payments):
    captured, *_ = payments

    assert generate_disputes(captured, seed=1, dispute_probability=0.3) == (
        generate_disputes(captured, seed=1, dispute_probability=0.3)
    )
    assert generate_disputes(captured, seed=1, dispute_probability=0.3) != (
        generate_disputes(captured, seed=2, dispute_probability=0.3)
    )


def test_dispute_rate_is_close_to_the_configured_probability(payments):
    captured, *_ = payments

    disputes = generate_disputes(captured, seed=3, dispute_probability=0.1)

    assert 0.07 < len(group(disputes)) / len(captured) < 0.13


def test_every_generated_dispute_reconciles_and_validates(payments):
    captured, *_ = payments
    by_id = {p[0]["transaction_id"]: p for p in captured}
    refunds = generate_refunds(captured, seed=4, refund_probability=0.3)

    disputes = generate_disputes(
        captured,
        seed=5,
        dispute_probability=0.5,
        partial_probability=0.6,
        review_probability=0.5,
        refund_events=refunds,
    )

    grouped = group(disputes)
    refunds_by_id = group(refunds)
    assert grouped

    for original_id, events in grouped.items():
        result = reconcile_disputes(
            by_id[original_id], events, refunds_by_id.get(original_id)
        )
        assert result["reconciled"] is True

        by_transaction = {}
        for event in events:
            by_transaction.setdefault(event["transaction_id"], []).append(event)

        for dispute in by_transaction.values():
            validate_transaction_lifecycle(dispute)


def test_uncaptured_and_declined_payments_are_never_disputed(payments):
    _, uncaptured, declined = payments

    assert generate_disputes(
        [*uncaptured, *declined], seed=6, dispute_probability=1.0
    ) == []


def test_probability_one_disputes_every_captured_payment(payments):
    captured, *_ = payments

    disputes = generate_disputes(
        captured, seed=7, dispute_probability=1.0, partial_probability=0.0
    )

    assert len(group(disputes)) == len(captured)


def test_outcome_probabilities_control_the_final_status(payments):
    captured, *_ = payments

    def outcomes(**kwargs):
        events = generate_disputes(
            captured[:300], seed=8, dispute_probability=1.0, **kwargs
        )
        return set(final_statuses(events).values())

    assert outcomes(withdraw_probability=1.0) == {"WITHDRAWN"}
    assert outcomes(
        withdraw_probability=0.0, merchant_win_probability=1.0
    ) == {"CHARGEBACK_REVERSED"}
    assert outcomes(
        withdraw_probability=0.0, merchant_win_probability=0.0
    ) == {"CHARGEBACK_COMPLETED"}


def test_review_probability_controls_the_review_step(payments):
    captured, *_ = payments

    def reviewed(probability):
        events = generate_disputes(
            captured[:200], seed=9, dispute_probability=1.0,
            review_probability=probability,
        )
        return {
            e["payload"]["dispute_status"] for e in events
        } & {"UNDER_REVIEW"}

    assert reviewed(1.0) == {"UNDER_REVIEW"}
    assert reviewed(0.0) == set()


def test_reasons_vary_and_include_fraud(payments):
    captured, *_ = payments

    disputes = generate_disputes(captured, seed=10, dispute_probability=0.5)
    reasons = Counter(
        e["payload"]["dispute_reason_code"]
        for e in disputes
        if e["event_sequence"] == 1
    )

    assert len(reasons) >= 5
    assert reasons["FRAUD"] > 0


def test_as_of_leaves_disputes_in_flight(payments):
    captured, *_ = payments
    cutoff = AS_OF + timedelta(days=60)

    disputes = generate_disputes(
        captured,
        seed=11,
        dispute_probability=1.0,
        withdraw_probability=0.0,
        as_of=cutoff,
    )

    assert disputes
    assert all(
        datetime.fromisoformat(e["event_timestamp"]) <= cutoff
        for e in disputes
    )

    statuses = set(final_statuses(disputes).values())
    assert statuses & {"OPENED", "UNDER_REVIEW", "CHARGEBACK_INITIATED"}

    everything = generate_disputes(
        captured, seed=11, dispute_probability=1.0, withdraw_probability=0.0
    )
    assert len(disputes) < len(everything)


def test_as_of_before_everything_yields_no_disputes(payments):
    captured, *_ = payments

    assert generate_disputes(
        captured, seed=12, dispute_probability=1.0,
        as_of=datetime(2000, 1, 1, tzinfo=timezone.utc),
    ) == []


def test_refunded_money_is_not_disputed(payments):
    captured, *_ = payments
    refunds = generate_refunds(
        captured, seed=13, refund_probability=1.0, partial_probability=0.0,
        failure_probability=0.0, second_refund_probability=0.0,
    )

    disputes = generate_disputes(
        captured, seed=13, dispute_probability=1.0, refund_events=refunds
    )

    assert disputes == []


def test_ids_are_unique(payments):
    captured, *_ = payments

    disputes = generate_disputes(captured, seed=14, dispute_probability=1.0)

    assert len({e["event_id"] for e in disputes}) == len(disputes)
    pairs = {(e["transaction_id"], e["event_sequence"]) for e in disputes}
    assert len(pairs) == len(disputes)


def test_no_delay_timing_is_accepted(payments):
    captured, *_ = payments

    assert generate_disputes(
        captured[:50], seed=15, dispute_probability=1.0,
        timing=NO_DELAY_TIMING,
    )


@pytest.mark.parametrize(
    "name",
    [
        "dispute_probability",
        "partial_probability",
        "review_probability",
        "withdraw_probability",
        "merchant_win_probability",
    ],
)
@pytest.mark.parametrize("value", [-0.1, 1.1, "0.5", True, None])
def test_invalid_probabilities_are_rejected(payments, name, value):
    captured, *_ = payments

    with pytest.raises(ValueError, match="between 0 and 1"):
        generate_disputes(captured[:5], **{name: value})


def test_invalid_inputs_are_rejected(payments):
    captured, *_ = payments

    with pytest.raises(ValueError, match="list of event lists"):
        generate_disputes("nope")

    with pytest.raises(ValueError, match="non-empty event list"):
        generate_disputes([[]])

    with pytest.raises(ValueError, match="timezone-aware"):
        generate_disputes(captured[:5], as_of=datetime(2027, 1, 1))
