
from datetime import datetime, timezone

from simulation.customers.generator import generate_customers
from simulation.cards.generator import generate_cards
from simulation.merchants.generator import generate_merchants


# Without as_of the generators use the current time, so two calls a moment
# apart differ. Reproducibility is only promised for a fixed as_of, which is
# what the world generator always passes.
AS_OF = datetime(2026, 12, 1, tzinfo=timezone.utc)


def test_customer_generation_is_reproducible():
    first = generate_customers(10, seed=123, as_of=AS_OF)
    second = generate_customers(10, seed=123, as_of=AS_OF)

    assert first == second


def test_card_and_merchant_generation_is_reproducible():
    customers = generate_customers(10, seed=123, as_of=AS_OF)

    assert (
        generate_cards(20, customers, seed=456, as_of=AS_OF)
        == generate_cards(20, customers, seed=456, as_of=AS_OF)
    )
    assert (
        generate_merchants(20, seed=789, as_of=AS_OF)
        == generate_merchants(20, seed=789, as_of=AS_OF)
    )


def test_customer_ids_are_unique():
    customers = generate_customers(100, seed=123)

    ids = [customer["customer_id"] for customer in customers]

    assert len(ids) == len(set(ids))


def test_card_customer_and_issuer_references_are_valid():
    customers = generate_customers(100, seed=123)
    cards = generate_cards(150, customers, seed=456)

    customer_ids = {customer["customer_id"] for customer in customers}
    issuer_ids = {f"iss-{index:03d}" for index in range(1, 6)}

    for card in cards:
        assert card["customer_id"] in customer_ids
        assert card["issuer_id"] in issuer_ids


def test_cards_do_not_contain_real_payment_credentials():
    customers = generate_customers(10, seed=123)
    cards = generate_cards(20, customers, seed=456)

    for card in cards:
        assert "card_number" not in card
        assert "pan" not in card
        assert "cvv" not in card
        assert card["card_token"].startswith("token-")


def test_merchant_references_are_valid():
    merchants = generate_merchants(100, seed=123)

    acquirer_ids = {f"acq-{index:03d}" for index in range(1, 6)}
    gateway_ids = {f"gw-{index:03d}" for index in range(1, 4)}

    for merchant in merchants:
        assert merchant["acquirer_id"] in acquirer_ids
        assert merchant["gateway_id"] in gateway_ids


def test_generator_counts():
    customers = generate_customers(100, seed=123)
    cards = generate_cards(150, customers, seed=456)
    merchants = generate_merchants(50, seed=789)

    assert len(customers) == 100
    assert len(cards) == 150
    assert len(merchants) == 50
