
import random
from datetime import datetime, timezone

from simulation.entities.generation import validate_count
from simulation.entities.reference_data import ISSUERS


def generate_cards(
    count: int,
    customers: list[dict],
    seed: int = 42,
) -> list[dict]:
    validate_count(count)

    if count > 0 and not customers:
        raise ValueError("Customers must exist before generating cards.")

    rng = random.Random(seed)
    current_year = datetime.now(timezone.utc).year

    cards = []

    for index in range(1, count + 1):
        customer = rng.choice(customers)
        issuer = rng.choice(ISSUERS)

        expiry_year = current_year + rng.randint(1, 5)
        expiry_month = rng.randint(1, 12)

        cards.append({
            "card_id": f"card-{index:09d}",
            "card_token": f"token-{index:012d}",
            "customer_id": customer["customer_id"],
            "issuer_id": issuer["issuer_id"],
            "card_brand": rng.choice(
                ["VISA", "MASTERCARD", "AMEX"]
            ),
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
