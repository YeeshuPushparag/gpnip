
from simulation.customers.generator import generate_customers
from simulation.cards.generator import generate_cards
from simulation.merchants.generator import generate_merchants
from simulation.merchants.terminals import generate_merchant_terminals
from simulation.transactions.generator import generate_transactions
from datetime import datetime, timezone

def build_test_data():
    customers = generate_customers(200, seed=10)
    cards = generate_cards(300, customers, seed=20)
    merchants = generate_merchants(50, seed=30)

    terminals = generate_merchant_terminals(
        merchants,
        seed=40,
    )

    return customers, cards, merchants, terminals


def test_terminal_references_are_valid():
    _, _, merchants, terminals = build_test_data()

    merchant_map = {
        merchant["merchant_id"]: merchant
        for merchant in merchants
    }

    for terminal in terminals:
        merchant = merchant_map[terminal["merchant_id"]]

        assert terminal["acquirer_id"] == merchant["acquirer_id"]
        assert terminal["gateway_id"] == merchant["gateway_id"]



def test_transaction_generation_is_reproducible():
    customers, cards, merchants, terminals = build_test_data()

    reference_time = datetime(
        2026, 12, 19, 10, 0, 0,
        tzinfo=timezone.utc,
    )

    first = generate_transactions(
        100,
        customers,
        cards,
        merchants,
        terminals,
        seed=50,
        as_of=reference_time,
    )

    second = generate_transactions(
        100,
        customers,
        cards,
        merchants,
        terminals,
        seed=50,
        as_of=reference_time,
    )

    assert first == second


def test_transaction_relationships_are_valid():
    customers, cards, merchants, terminals = build_test_data()

    transactions = generate_transactions(
        200, customers, cards, merchants, terminals, seed=60
    )

    customer_map = {x["customer_id"]: x for x in customers}
    card_map = {x["card_id"]: x for x in cards}
    merchant_map = {x["merchant_id"]: x for x in merchants}
    terminal_map = {x["terminal_id"]: x for x in terminals}

    for transaction in transactions:
        customer = customer_map[transaction["customer_id"]]
        card = card_map[transaction["card_id"]]
        merchant = merchant_map[transaction["merchant_id"]]
        terminal = terminal_map[transaction["terminal_id"]]

        assert card["customer_id"] == customer["customer_id"]
        assert terminal["merchant_id"] == merchant["merchant_id"]
        assert transaction["issuer_id"] == card["issuer_id"]
        assert transaction["acquirer_id"] == merchant["acquirer_id"]
        assert transaction["gateway_id"] == merchant["gateway_id"]


def test_transaction_amounts_are_valid():
    customers, cards, merchants, terminals = build_test_data()

    transactions = generate_transactions(
        100, customers, cards, merchants, terminals, seed=70
    )

    for transaction in transactions:
        assert isinstance(transaction["amount_minor"], int)
        assert transaction["amount_minor"] > 0
        assert transaction["currency_exponent"] == 2


def test_cross_border_flag_is_correct():
    customers, cards, merchants, terminals = build_test_data()

    transactions = generate_transactions(
        200, customers, cards, merchants, terminals, seed=80
    )

    for transaction in transactions:
        expected = (
            transaction["merchant_country_code"]
            != transaction["card_issuing_country_code"]
        )

        assert transaction["is_cross_border"] == expected
