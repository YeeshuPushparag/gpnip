from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.cards.generator import generate_cards
from simulation.customers.generator import generate_customers
from simulation.disputes.engine import reconcile_disputes
from simulation.disputes.generator import generate_disputes
from simulation.fraud.scenarios import (
    CARD_TESTING,
    DEFAULT_SCENARIO_WEIGHTS,
    FOREIGN_HIGH_VALUE,
    FRAUD_SCENARIOS,
    HIGH_VALUE_ANOMALY,
    HIGH_VALUE_CATEGORIES,
    VELOCITY_BURST,
    inject_fraud,
)
from simulation.merchants.generator import generate_merchants
from simulation.merchants.terminals import generate_merchant_terminals
from simulation.transactions.generator import (
    CATEGORY_AMOUNT_RANGES,
    build_transaction_record,
    generate_transactions,
)

AS_OF = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def world():
    customers = generate_customers(300, seed=1, as_of=AS_OF)
    cards = generate_cards(450, customers, seed=2, as_of=AS_OF)
    merchants = generate_merchants(100, seed=3)
    terminals = generate_merchant_terminals(merchants, seed=4)
    transactions = generate_transactions(
        3000, customers, cards, merchants, terminals, seed=5, as_of=AS_OF
    )

    return {
        "customers": customers,
        "cards": cards,
        "merchants": merchants,
        "terminals": terminals,
        "transactions": transactions,
    }


def inject(world, **kwargs):
    kwargs.setdefault("seed", 1)
    return inject_fraud(
        world["transactions"],
        world["cards"],
        world["merchants"],
        world["terminals"],
        **kwargs,
    )


def cases_of(transactions, labels, scenario):
    by_id = {t["transaction_id"]: t for t in transactions}
    cases = {}

    for label in labels:
        if label["fraud_scenario"] == scenario:
            cases.setdefault(label["fraud_case_id"], []).append(
                by_id[label["transaction_id"]]
            )

    return list(cases.values())


def when(transaction):
    return datetime.fromisoformat(transaction["transaction_timestamp"])


# ------------------------- shared transaction builder ---------------------

def test_build_transaction_record_matches_generated_transactions(world):
    cards = {c["card_id"]: c for c in world["cards"]}
    merchants = {m["merchant_id"]: m for m in world["merchants"]}
    terminals = {t["terminal_id"]: t for t in world["terminals"]}

    for original in world["transactions"][:50]:
        rebuilt = build_transaction_record(
            original["customer_id"],
            cards[original["card_id"]],
            merchants[original["merchant_id"]],
            terminals[original["terminal_id"]],
            original["amount_minor"],
            when(original),
        )

        assert {"transaction_id": original["transaction_id"], **rebuilt} == (
            original
        )


# --------------------------------- shape ----------------------------------

def test_injection_is_reproducible(world):
    assert inject(world, seed=7, fraud_rate=0.03) == inject(
        world, seed=7, fraud_rate=0.03
    )
    assert inject(world, seed=7, fraud_rate=0.03) != inject(
        world, seed=8, fraud_rate=0.03
    )


def test_one_label_per_transaction_and_ids_stay_chronological(world):
    transactions, labels = inject(world, fraud_rate=0.03)

    assert len(labels) == len(transactions)
    assert [t["transaction_id"] for t in transactions] == [
        l["transaction_id"] for l in labels
    ]
    assert [t["transaction_id"] for t in transactions] == [
        f"txn-{i:012d}" for i in range(1, len(transactions) + 1)
    ]

    stamps = [when(t) for t in transactions]
    assert stamps == sorted(stamps)


def test_legitimate_transactions_are_preserved(world):
    transactions, labels = inject(world, fraud_rate=0.05)

    def key(t):
        return tuple(sorted(
            (k, v) for k, v in t.items() if k != "transaction_id"
        ))

    kept = Counter(
        key(t)
        for t, l in zip(transactions, labels)
        if not l["is_fraud"]
    )

    assert kept == Counter(key(t) for t in world["transactions"])


def test_fraud_rate_is_close_to_the_target(world):
    transactions, labels = inject(world, fraud_rate=0.03)

    share = sum(l["is_fraud"] for l in labels) / len(transactions)

    assert 0.03 <= share < 0.045


def test_zero_fraud_rate_changes_nothing(world):
    transactions, labels = inject(world, fraud_rate=0.0)

    assert transactions == world["transactions"]
    assert not any(l["is_fraud"] for l in labels)
    assert all(
        l["fraud_scenario"] is None and l["fraud_case_id"] is None
        for l in labels
    )


def test_label_fields_are_consistent(world):
    _, labels = inject(world, fraud_rate=0.05)

    fraud = [l for l in labels if l["is_fraud"]]

    assert fraud
    assert all(set(l) == {
        "transaction_id", "is_fraud", "fraud_scenario", "fraud_case_id"
    } for l in labels)
    assert all(l["fraud_scenario"] in FRAUD_SCENARIOS for l in fraud)
    assert all(
        l["fraud_case_id"].startswith("fraud-case-") for l in fraud
    )


def test_every_scenario_appears_with_default_weights(world):
    _, labels = inject(world, fraud_rate=0.08)

    assert {l["fraud_scenario"] for l in labels if l["is_fraud"]} == set(
        FRAUD_SCENARIOS
    )


def test_cases_stay_on_one_card_and_inside_the_data_window(world):
    transactions, labels = inject(world, fraud_rate=0.08)

    first = min(when(t) for t in world["transactions"])
    last = max(when(t) for t in world["transactions"])
    cards = {c["card_id"]: c for c in world["cards"]}

    by_id = {t["transaction_id"]: t for t in transactions}
    cases = {}

    for label in labels:
        if label["is_fraud"]:
            cases.setdefault(label["fraud_case_id"], []).append(
                by_id[label["transaction_id"]]
            )

    for case in cases.values():
        assert len({t["card_id"] for t in case}) == 1

        for t in case:
            card = cards[t["card_id"]]
            assert t["customer_id"] == card["customer_id"]
            assert t["issuer_id"] == card["issuer_id"]
            assert first <= when(t) <= last


def test_injected_transactions_flow_through_authorization(world):
    transactions, labels = inject(world, fraud_rate=0.05)

    fraud = [
        t for t, l in zip(transactions, labels) if l["is_fraud"]
    ]

    assert fraud

    for transaction in fraud:
        event = authorize_transaction(transaction)
        assert event["transaction_id"] == transaction["transaction_id"]


# ------------------------------ the scenarios ------------------------------

def only(scenario):
    return {scenario: 1}


def test_card_testing_pattern(world):
    transactions, labels = inject(
        world, fraud_rate=0.05, scenario_weights=only(CARD_TESTING)
    )
    cases = cases_of(transactions, labels, CARD_TESTING)

    assert cases

    for case in cases:
        case.sort(key=when)
        tiny = [t for t in case if t["amount_minor"] <= 500]

        assert len(tiny) >= 4
        assert len({t["merchant_id"] for t in tiny}) == 1
        assert {t["channel"] for t in case} == {"ECOMMERCE"}
        assert when(tiny[-1]) - when(tiny[0]) <= timedelta(minutes=15)


def test_velocity_burst_pattern(world):
    transactions, labels = inject(
        world, fraud_rate=0.05, scenario_weights=only(VELOCITY_BURST)
    )
    cases = cases_of(transactions, labels, VELOCITY_BURST)

    assert cases

    for case in cases:
        case.sort(key=when)

        assert len(case) >= 5
        assert when(case[-1]) - when(case[0]) <= timedelta(minutes=60)
        assert len({t["merchant_id"] for t in case}) >= 2


def test_foreign_high_value_pattern(world):
    transactions, labels = inject(
        world, fraud_rate=0.05, scenario_weights=only(FOREIGN_HIGH_VALUE)
    )
    cases = cases_of(transactions, labels, FOREIGN_HIGH_VALUE)

    assert cases

    for case in cases:
        assert 1 <= len(case) <= 3

        for t in case:
            low, high = CATEGORY_AMOUNT_RANGES[t["merchant_category"]]

            assert t["is_cross_border"] is True
            assert t["amount_minor"] >= low + (high - low) * 0.7 - 1
            assert t["merchant_category"] in HIGH_VALUE_CATEGORIES


def test_high_value_anomaly_pattern(world):
    transactions, labels = inject(
        world, fraud_rate=0.05, scenario_weights=only(HIGH_VALUE_ANOMALY)
    )
    cases = cases_of(transactions, labels, HIGH_VALUE_ANOMALY)

    assert cases

    for (t,) in cases:
        low, high = CATEGORY_AMOUNT_RANGES[t["merchant_category"]]

        assert t["amount_minor"] >= low + (high - low) * 0.9 - 1
        assert 1 <= when(t).hour <= 4


def test_scenario_weights_are_respected(world):
    _, labels = inject(
        world,
        fraud_rate=0.05,
        scenario_weights={CARD_TESTING: 1, HIGH_VALUE_ANOMALY: 1},
    )

    assert {l["fraud_scenario"] for l in labels if l["is_fraud"]} == {
        CARD_TESTING, HIGH_VALUE_ANOMALY
    }


def test_default_weights_cover_every_scenario():
    assert set(DEFAULT_SCENARIO_WEIGHTS) == set(FRAUD_SCENARIOS)


# ------------------------------- validation --------------------------------

@pytest.mark.parametrize("rate", [-0.1, 1.0, 1.5, "0.1", True, None])
def test_invalid_fraud_rate_is_rejected(world, rate):
    with pytest.raises(ValueError):
        inject(world, fraud_rate=rate)


@pytest.mark.parametrize(
    "weights",
    [{"UNKNOWN": 1}, {CARD_TESTING: -1}, {CARD_TESTING: "2"}, {CARD_TESTING: True}],
)
def test_invalid_scenario_weights_are_rejected(world, weights):
    with pytest.raises(ValueError):
        inject(world, fraud_rate=0.02, scenario_weights=weights)


def test_empty_transactions_are_rejected(world):
    with pytest.raises(ValueError, match="non-empty list"):
        inject_fraud(
            [], world["cards"], world["merchants"], world["terminals"]
        )


def test_scenarios_the_entities_cannot_support_are_skipped(world):
    no_ecommerce = [
        t for t in world["terminals"] if t["terminal_type"] != "ECOMMERCE"
    ]

    transactions, labels = inject_fraud(
        world["transactions"], world["cards"], world["merchants"],
        no_ecommerce, seed=1, fraud_rate=0.05,
    )

    used = {l["fraud_scenario"] for l in labels if l["is_fraud"]}

    assert used and CARD_TESTING not in used


def test_no_buildable_scenario_is_an_error(world):
    no_ecommerce = [
        t for t in world["terminals"] if t["terminal_type"] != "ECOMMERCE"
    ]

    with pytest.raises(ValueError, match="No fraud scenario can be built"):
        inject_fraud(
            world["transactions"], world["cards"], world["merchants"],
            no_ecommerce, seed=1, fraud_rate=0.05,
            scenario_weights=only(CARD_TESTING),
        )

    with pytest.raises(ValueError, match="No fraud scenario can be built"):
        inject_fraud(
            world["transactions"], [], world["merchants"],
            world["terminals"], seed=1, fraud_rate=0.05,
        )


def test_short_data_window_is_rejected(world):
    short = [
        {**t, "transaction_timestamp": (AS_OF - timedelta(minutes=i)).isoformat()}
        for i, t in enumerate(world["transactions"][:20])
    ]

    with pytest.raises(ValueError, match="at least three hours"):
        inject_fraud(
            short, world["cards"], world["merchants"], world["terminals"],
            fraud_rate=0.1,
        )

    inject_fraud(
        short, world["cards"], world["merchants"], world["terminals"],
        fraud_rate=0.0,
    )


# ------------------------- fraud ground truth in disputes ------------------

@pytest.fixture(scope="module")
def payments_and_fraud(world):
    transactions, labels = inject_fraud(
        world["transactions"], world["cards"], world["merchants"],
        world["terminals"], seed=3, fraud_rate=0.05,
    )
    fraud_ids = {l["transaction_id"] for l in labels if l["is_fraud"]}

    payments = []

    for transaction in transactions:
        authorization = authorize_transaction(transaction)

        if authorization["event_type"] == "AUTHORIZATION_APPROVED":
            payments.append(
                [authorization, capture_transaction(transaction, authorization)]
            )

    return payments, fraud_ids


def fraud_payment_ids(payments, fraud_ids):
    return {p[0]["transaction_id"] for p in payments} & fraud_ids


def test_fraud_payments_are_disputed_as_fraud_in_full(payments_and_fraud):
    payments, fraud_ids = payments_and_fraud
    approved_fraud = fraud_payment_ids(payments, fraud_ids)
    assert approved_fraud

    disputes = generate_disputes(
        payments,
        seed=1,
        dispute_probability=0.0,
        fraud_transaction_ids=fraud_ids,
        fraud_dispute_probability=1.0,
    )

    disputed = {
        e["payload"]["original_transaction_id"] for e in disputes
    }
    assert disputed == approved_fraud

    by_id = {p[0]["transaction_id"]: p for p in payments}

    for event in disputes:
        assert event["payload"]["dispute_reason_code"] == "FRAUD"

        if event["event_sequence"] == 1:
            original = by_id[event["payload"]["original_transaction_id"]]
            assert event["payload"]["disputed_amount"] == (
                original[1]["payload"]["capture_amount"]
            )


def test_fraud_disputes_reconcile(payments_and_fraud):
    payments, fraud_ids = payments_and_fraud
    by_id = {p[0]["transaction_id"]: p for p in payments}

    disputes = generate_disputes(
        payments, seed=2, dispute_probability=0.0,
        fraud_transaction_ids=fraud_ids, fraud_dispute_probability=1.0,
    )

    grouped = {}
    for event in disputes:
        grouped.setdefault(
            event["payload"]["original_transaction_id"], []
        ).append(event)

    for original_id, events in grouped.items():
        assert reconcile_disputes(by_id[original_id], events)["reconciled"]


def test_zero_fraud_dispute_probability_disputes_no_fraud(payments_and_fraud):
    payments, fraud_ids = payments_and_fraud

    assert generate_disputes(
        payments, seed=3, dispute_probability=0.0,
        fraud_transaction_ids=fraud_ids, fraud_dispute_probability=0.0,
    ) == []


def test_legitimate_payments_are_unaffected_by_fraud_ids(payments_and_fraud):
    payments, fraud_ids = payments_and_fraud
    legit = [p for p in payments if p[0]["transaction_id"] not in fraud_ids]

    assert generate_disputes(
        legit, seed=4, dispute_probability=0.3,
        fraud_transaction_ids=fraud_ids,
    ) == generate_disputes(legit, seed=4, dispute_probability=0.3)


def test_no_fraud_ids_matches_the_previous_behaviour(payments_and_fraud):
    payments, _ = payments_and_fraud

    assert generate_disputes(
        payments, seed=5, dispute_probability=0.2
    ) == generate_disputes(
        payments, seed=5, dispute_probability=0.2,
        fraud_transaction_ids=set(),
    )


def test_invalid_fraud_dispute_inputs_are_rejected(payments_and_fraud):
    payments, _ = payments_and_fraud

    with pytest.raises(ValueError, match="between 0 and 1"):
        generate_disputes(
            payments[:5], fraud_dispute_probability=1.5
        )

    with pytest.raises(ValueError, match="must be a set"):
        generate_disputes(payments[:5], fraud_transaction_ids=["txn-1"])
