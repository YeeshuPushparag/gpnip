
import random
from datetime import timezone

from simulation.entities.generation import create_faker, validate_count
from simulation.entities.reference_data import (
    ACQUIRERS,
    GEOGRAPHIES,
    MERCHANT_CATEGORIES,
    PAYMENT_GATEWAYS,
)


def generate_merchants(count: int, seed: int = 42) -> list[dict]:
    validate_count(count)

    rng = random.Random(seed)
    fake = create_faker(seed)

    merchants = []

    for index in range(1, count + 1):
        geography = rng.choice(GEOGRAPHIES)
        category = rng.choice(MERCHANT_CATEGORIES)
        acquirer = rng.choice(ACQUIRERS)
        gateway = rng.choice(PAYMENT_GATEWAYS)

        created_at = fake.date_time_between(
            start_date="-8y",
            end_date="now",
            tzinfo=timezone.utc,
        )

        merchants.append({
            "merchant_id": f"merch-{index:09d}",
            "merchant_name": fake.company(),
            "merchant_category_code": category["mcc"],
            "merchant_category": category["category"],
            "country_code": geography["country_code"],
            "country": geography["country"],
            "city": rng.choice(geography["cities"]),
            "currency_code": geography["currency_code"],
            "acquirer_id": acquirer["acquirer_id"],
            "gateway_id": gateway["gateway_id"],
            "merchant_status": rng.choices(
                ["ACTIVE", "INACTIVE", "SUSPENDED"],
                weights=[95, 3, 2],
                k=1,
            )[0],
            "created_at": created_at.isoformat(),
        })

    return merchants
