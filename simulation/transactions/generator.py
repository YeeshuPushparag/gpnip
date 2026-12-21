
import random
from datetime import datetime, timedelta, timezone

from faker import Faker

from simulation.entities.generation import validate_count


CATEGORY_AMOUNT_RANGES = {
    "GROCERY": (100, 150000),
    "RESTAURANT": (500, 50000),
    "DEPARTMENT_STORE": (1000, 500000),
    "ELECTRONICS": (1000, 2500000),
    "AIRLINES": (5000, 5000000),
    "FUEL": (500, 20000),
    "PHARMACY": (100, 50000),
    "ENTERTAINMENT": (500, 100000),
    "CLOTHING": (1000, 300000),
    "FAST_FOOD": (300, 25000),
}


def build_transaction_record(
    customer_id: str,
    card: dict,
    merchant: dict,
    terminal: dict,
    amount_minor: int,
    timestamp: datetime,
) -> dict:
    """
    Build one purchase transaction (without its ``transaction_id``).

    Shared by the transaction generator and the fraud scenario injector so
    every transaction has exactly the same shape.
    """
    return {
        "customer_id": customer_id,
        "card_id": card["card_id"],
        "merchant_id": merchant["merchant_id"],
        "merchant_category_code": merchant["merchant_category_code"],
        "merchant_category": merchant["merchant_category"],
        "terminal_id": terminal["terminal_id"],
        "issuer_id": card["issuer_id"],
        "acquirer_id": merchant["acquirer_id"],
        "gateway_id": merchant["gateway_id"],
        "amount_minor": amount_minor,
        "currency_code": merchant["currency_code"],
        "currency_exponent": 2,
        "transaction_type": "PURCHASE",
        "channel": terminal["terminal_type"],
        "merchant_country_code": merchant["country_code"],
        "card_issuing_country_code": card["issuing_country_code"],
        "is_cross_border": (
            merchant["country_code"] != card["issuing_country_code"]
        ),
        "transaction_status": "PENDING_AUTHORIZATION",
        "transaction_timestamp": timestamp.isoformat(),
    }


def generate_transactions(
    count: int,
    customers: list[dict],
    cards: list[dict],
    merchants: list[dict],
    terminals: list[dict],
    seed: int = 42,
    as_of: datetime | None = None,
    domestic_merchant_probability: float = 0.92,
) -> list[dict]:
    """
    Generate synthetic purchase transactions, ordered by time.

    Customers mostly shop in their own country
    (``domestic_merchant_probability``), so cross-border activity is the
    exception rather than the norm. Transaction IDs are assigned in
    chronological order.
    """

    validate_count(count)

    if not 0.0 <= domestic_merchant_probability <= 1.0:
        raise ValueError(
            "domestic_merchant_probability must be between 0 and 1."
        )

    if count == 0:
        return []

    if not customers or not cards or not merchants or not terminals:
        raise ValueError(
            "Customers, cards, merchants and terminals are required."
        )

    if as_of is None:
        as_of = datetime.now(timezone.utc)

    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be a timezone-aware datetime.")

    as_of = as_of.astimezone(timezone.utc)
    start_date = as_of - timedelta(days=90)

    rng = random.Random(seed)

    fake = Faker("en_US")
    fake.seed_instance(seed)

    active_customers = {
        customer["customer_id"]: customer
        for customer in customers
        if customer["customer_status"] == "ACTIVE"
    }

    active_cards_by_customer = {}

    for card in cards:
        if (
            card["card_status"] == "ACTIVE"
            and card["customer_id"] in active_customers
        ):
            active_cards_by_customer.setdefault(
                card["customer_id"], []
            ).append(card)

    eligible_customers = [
        customer
        for customer_id, customer in active_customers.items()
        if customer_id in active_cards_by_customer
    ]

    active_merchants = {
        merchant["merchant_id"]: merchant
        for merchant in merchants
        if merchant["merchant_status"] == "ACTIVE"
    }

    active_terminals_by_merchant = {}

    for terminal in terminals:
        if (
            terminal["terminal_status"] == "ACTIVE"
            and terminal["merchant_id"] in active_merchants
        ):
            active_terminals_by_merchant.setdefault(
                terminal["merchant_id"], []
            ).append(terminal)

    eligible_merchants = [
        merchant
        for merchant_id, merchant in active_merchants.items()
        if merchant_id in active_terminals_by_merchant
    ]

    if not eligible_customers:
        raise ValueError("No eligible customers with active cards.")

    if not eligible_merchants:
        raise ValueError("No eligible merchants with active terminals.")

    merchants_by_country = {}

    for merchant in eligible_merchants:
        merchants_by_country.setdefault(
            merchant["country_code"], []
        ).append(merchant)

    timed_transactions = []

    for _ in range(count):

        customer = rng.choice(eligible_customers)

        card = rng.choice(
            active_cards_by_customer[customer["customer_id"]]
        )

        domestic_merchants = merchants_by_country.get(
            customer["country_code"]
        )

        if (
            domestic_merchants
            and rng.random() < domestic_merchant_probability
        ):
            merchant = rng.choice(domestic_merchants)
        else:
            merchant = rng.choice(eligible_merchants)

        terminal = rng.choice(
            active_terminals_by_merchant[merchant["merchant_id"]]
        )

        amount_min, amount_max = CATEGORY_AMOUNT_RANGES[
            merchant["merchant_category"]
        ]

        amount_minor = rng.randint(amount_min, amount_max)

        transaction_timestamp = fake.date_time_between(
            start_date=start_date,
            end_date=as_of,
            tzinfo=timezone.utc,
        )

        timed_transactions.append((
            transaction_timestamp,
            build_transaction_record(
                customer["customer_id"],
                card,
                merchant,
                terminal,
                amount_minor,
                transaction_timestamp,
            ),
        ))

    # Chronological order (stable for equal timestamps); IDs follow time.
    timed_transactions.sort(key=lambda item: item[0])

    transactions = []

    for index, (_, fields) in enumerate(timed_transactions, start=1):
        transactions.append({
            "transaction_id": f"txn-{index:012d}",
            **fields,
        })

    return transactions
