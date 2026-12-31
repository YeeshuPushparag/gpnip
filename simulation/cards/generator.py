
import random
from datetime import datetime, timezone

from simulation.entities.generation import validate_count
from simulation.entities.reference_data import ISSUERS


def generate_cards(
    count: int,
    customers: list[dict],
    seed: int = 42,
    home_issuer_probability: float = 0.97,
    as_of: datetime | None = None,
) -> list[dict]:
    """
    Generate synthetic cards.

    Most cards are issued by a bank in the customer's own country
    (``home_issuer_probability``); the rest use any issuer. ``as_of`` sets the
    reference year for expiry dates and defaults to now.
    """
    validate_count(count)

    if count > 0 and not customers:
        raise ValueError("Customers must exist before generating cards.")

    if not 0.0 <= home_issuer_probability <= 1.0:
        raise ValueError("home_issuer_probability must be between 0 and 1.")

    if as_of is None:
        as_of = datetime.now(timezone.utc)

    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be a timezone-aware datetime.")

    rng = random.Random(seed)
    current_year = as_of.astimezone(timezone.utc).year

    issuers_by_country = {}
    for issuer in ISSUERS:
        issuers_by_country.setdefault(
            issuer["country_code"], []
        ).append(issuer)

    cards = []

    for index in range(1, count + 1):
        customer = rng.choice(customers)

        home_issuers = issuers_by_country.get(customer["country_code"])

        if home_issuers and rng.random() < home_issuer_probability:
            issuer = rng.choice(home_issuers)
        else:
            issuer = rng.choice(ISSUERS)

        expiry_year = current_year + rng.randint(1, 5)
        expiry_month = rng.randint(1, 12)

        # Not used. Without this draw, the same seed would give other cards than the world in S3 has.
        rng.choice(range(3))

        cards.append({
            "card_id": f"card-{index:09d}",
            "card_token": f"token-{index:012d}",
            "customer_id": customer["customer_id"],
            "issuer_id": issuer["issuer_id"],
            "card_type": rng.choice(
                ["CREDIT", "DEBIT", "PREPAID"]
            ),
            "issuing_country_code": issuer["country_code"],
            "billing_country_code": customer["country_code"],
            "expiry_month": expiry_month,
            "expiry_year": expiry_year,
            "card_status": rng.choices(
                ["ACTIVE", "BLOCKED", "CLOSED"],
                weights=[95, 3, 2],
                k=1,
            )[0],
        })

    return cards
