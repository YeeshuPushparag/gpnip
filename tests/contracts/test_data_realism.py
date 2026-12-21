"""Realistic baselines for generated data.

Fraud and authentication signals (unusual location, cross-border activity,
velocity) only mean something against a realistic baseline, so these tests
pin down the baseline behaviour of the generators.
"""
from datetime import datetime, timezone

import pytest

from simulation.cards.generator import generate_cards
from simulation.customers.generator import generate_customers
from simulation.entities.reference_data import ISSUERS
from simulation.merchants.generator import generate_merchants
from simulation.merchants.terminals import generate_merchant_terminals
from simulation.transactions.generator import generate_transactions

AS_OF = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
ISSUER_COUNTRY = {i["issuer_id"]: i["country_code"] for i in ISSUERS}


def build(count=2000, **transaction_options):
    customers = generate_customers(400, seed=1, as_of=AS_OF)
    cards = generate_cards(600, customers, seed=2, as_of=AS_OF)
    merchants = generate_merchants(200, seed=3)
    terminals = generate_merchant_terminals(merchants, seed=4)
    transactions = generate_transactions(
        count, customers, cards, merchants, terminals,
        seed=5, as_of=AS_OF, **transaction_options,
    )
    return customers, cards, merchants, transactions


def test_transactions_are_in_chronological_order_with_ordered_ids():
    *_, transactions = build()

    timestamps = [
        datetime.fromisoformat(t["transaction_timestamp"])
        for t in transactions
    ]

    assert timestamps == sorted(timestamps)

    ids = [t["transaction_id"] for t in transactions]
    assert ids == sorted(ids)
    assert ids[0] == "txn-000000000001"
    assert len(set(ids)) == len(ids)


def test_most_transactions_are_domestic():
    *_, transactions = build()

    cross_border = sum(t["is_cross_border"] for t in transactions)

    assert cross_border / len(transactions) < 0.15


def test_cross_border_is_still_present():
    *_, transactions = build()

    assert any(t["is_cross_border"] for t in transactions)


def test_domestic_probability_is_configurable():
    *_, all_domestic = build(domestic_merchant_probability=1.0)
    *_, mixed = build(domestic_merchant_probability=0.0)

    domestic_rate = 1 - sum(t["is_cross_border"] for t in all_domestic) / len(
        all_domestic
    )
    mixed_rate = 1 - sum(t["is_cross_border"] for t in mixed) / len(mixed)

    assert domestic_rate > 0.9
    assert mixed_rate < 0.5


@pytest.mark.parametrize("value", [-0.1, 1.1])
def test_invalid_domestic_probability_is_rejected(value):
    customers, cards, merchants, _ = build(count=1)
    terminals = generate_merchant_terminals(merchants, seed=4)

    with pytest.raises(ValueError, match="domestic_merchant_probability"):
        generate_transactions(
            1, customers, cards, merchants, terminals,
            domestic_merchant_probability=value,
        )


def test_transactions_carry_merchant_category():
    _, _, merchants, transactions = build(count=200)
    by_id = {m["merchant_id"]: m for m in merchants}

    for transaction in transactions:
        merchant = by_id[transaction["merchant_id"]]
        assert (
            transaction["merchant_category_code"]
            == merchant["merchant_category_code"]
        )
        assert (
            transaction["merchant_category"]
            == merchant["merchant_category"]
        )


def test_cards_use_home_country_issuer_when_probability_is_one():
    customers = generate_customers(200, seed=1, as_of=AS_OF)
    cards = generate_cards(
        300, customers, seed=2, home_issuer_probability=1.0, as_of=AS_OF
    )
    country = {c["customer_id"]: c["country_code"] for c in customers}

    for card in cards:
        assert (
            ISSUER_COUNTRY[card["issuer_id"]] == country[card["customer_id"]]
        )


def test_most_cards_use_home_country_issuer_by_default():
    customers = generate_customers(500, seed=1, as_of=AS_OF)
    cards = generate_cards(1000, customers, seed=2, as_of=AS_OF)
    country = {c["customer_id"]: c["country_code"] for c in customers}

    home = sum(
        ISSUER_COUNTRY[c["issuer_id"]] == country[c["customer_id"]]
        for c in cards
    )

    assert home / len(cards) > 0.9


def test_invalid_home_issuer_probability_is_rejected():
    customers = generate_customers(5, seed=1, as_of=AS_OF)

    with pytest.raises(ValueError, match="home_issuer_probability"):
        generate_cards(5, customers, home_issuer_probability=1.5, as_of=AS_OF)


def test_customers_and_cards_are_reproducible_with_fixed_as_of():
    first_customers = generate_customers(50, seed=7, as_of=AS_OF)
    second_customers = generate_customers(50, seed=7, as_of=AS_OF)

    assert first_customers == second_customers
    assert generate_cards(
        80, first_customers, seed=8, as_of=AS_OF
    ) == generate_cards(80, second_customers, seed=8, as_of=AS_OF)


def test_customer_creation_dates_do_not_exceed_as_of():
    customers = generate_customers(100, seed=7, as_of=AS_OF)

    for customer in customers:
        assert datetime.fromisoformat(customer["created_at"]) <= AS_OF


def test_card_expiry_is_relative_to_as_of():
    customers = generate_customers(50, seed=7, as_of=AS_OF)
    cards = generate_cards(100, customers, seed=8, as_of=AS_OF)

    for card in cards:
        assert AS_OF.year + 1 <= card["expiry_year"] <= AS_OF.year + 5


def test_naive_as_of_is_rejected():
    naive = datetime(2026, 12, 19, 10, 0, 0)

    with pytest.raises(ValueError, match="timezone-aware"):
        generate_customers(1, as_of=naive)

    customers = generate_customers(1, as_of=AS_OF)

    with pytest.raises(ValueError, match="timezone-aware"):
        generate_cards(1, customers, as_of=naive)
