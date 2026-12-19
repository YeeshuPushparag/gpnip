
from dataclasses import replace

from simulation.customers.generator import generate_customers
from simulation.cards.generator import generate_cards
from simulation.merchants.generator import generate_merchants
from simulation.merchants.terminals import generate_merchant_terminals
from simulation.transactions.generator import generate_transactions

from simulation.authorization.engine import (
    authorize_transaction,
    authorize_transactions,
)
from simulation.authorization.policies import ISSUER_POLICIES


def build_transactions():
    customers = generate_customers(200, seed=10)
    cards = generate_cards(300, customers, seed=20)
    merchants = generate_merchants(50, seed=30)

    terminals = generate_merchant_terminals(
        merchants,
        seed=40,
    )

    return generate_transactions(
        200,
        customers,
        cards,
        merchants,
        terminals,
        seed=50,
    )


def test_valid_transaction_is_approved():
    transaction = build_transactions()[0]

    event = authorize_transaction(transaction)

    assert event["event_type"] == "AUTHORIZATION_APPROVED"
    assert event["payload"]["authorization_status"] == "APPROVED"
    assert event["payload"]["response_code"] == "00"


def test_transaction_above_issuer_limit_is_declined():
    transaction = build_transactions()[0]

    policy = ISSUER_POLICIES[transaction["issuer_id"]]

    transaction["amount_minor"] = (
        policy.max_transaction_amount_minor + 1
    )

    event = authorize_transaction(transaction)

    assert event["event_type"] == "AUTHORIZATION_DECLINED"
    assert event["payload"]["response_code"] == "61"


def test_cross_border_transaction_can_be_restricted():
    transaction = build_transactions()[0]

    transaction["issuer_id"] = "iss-004"
    transaction["is_cross_border"] = True

    event = authorize_transaction(transaction)

    assert event["event_type"] == "AUTHORIZATION_DECLINED"
    assert event["payload"]["response_code"] == "62"


def test_non_positive_amount_is_declined():
    transaction = build_transactions()[0]
    transaction["amount_minor"] = 0

    event = authorize_transaction(transaction)

    assert event["event_type"] == "AUTHORIZATION_DECLINED"
    assert event["payload"]["response_code"] == "13"


def test_unsupported_currency_is_declined():
    transaction = build_transactions()[0]
    transaction["currency_code"] = "XYZ"

    event = authorize_transaction(transaction)

    assert event["event_type"] == "AUTHORIZATION_DECLINED"
    assert event["payload"]["response_code"] == "57"


def test_transaction_not_pending_authorization_is_declined():
    transaction = build_transactions()[0]
    transaction["transaction_status"] = "SETTLED"

    event = authorize_transaction(transaction)

    assert event["event_type"] == "AUTHORIZATION_DECLINED"
    assert event["payload"]["response_code"] == "12"


def test_authorization_event_is_reproducible():
    transaction = build_transactions()[0]

    first = authorize_transaction(transaction)
    second = authorize_transaction(transaction)

    assert first == second


def test_authorization_event_has_required_envelope_fields():
    transaction = build_transactions()[0]

    event = authorize_transaction(transaction)

    assert event["event_id"]
    assert event["transaction_id"] == transaction["transaction_id"]
    assert event["correlation_id"]
    assert event["event_sequence"] == 1
    assert event["schema_version"] == "1.0"
    assert event["source_system"] == "payment_switch"


def test_batch_authorization_returns_one_event_per_transaction():
    transactions = build_transactions()[:25]

    events = authorize_transactions(transactions)

    assert len(events) == 25

    assert {
        event["transaction_id"] for event in events
    } == {
        transaction["transaction_id"] for transaction in transactions
    }


def test_authorization_ids_are_unique():
    transactions = build_transactions()
    events = authorize_transactions(transactions)

    event_ids = [event["event_id"] for event in events]
    authorization_ids = [
        event["payload"]["authorization_id"] for event in events
    ]

    assert len(event_ids) == len(set(event_ids))
    assert len(authorization_ids) == len(set(authorization_ids))
