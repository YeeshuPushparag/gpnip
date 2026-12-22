
import random
from datetime import datetime, timedelta, timezone

from simulation.entities.generation import create_faker, validate_count
from simulation.entities.reference_data import (
    ACQUIRERS,
    GEOGRAPHIES,
    MERCHANT_CATEGORIES,
    PAYMENT_GATEWAYS,
)


def generate_merchants(
    count: int,
    seed: int = 42,
    as_of: datetime | None = None,
) -> list[dict]:
    """
    Generate synthetic merchants.

    ``as_of`` fixes the moment merchants' ``created_at`` is measured against
    (they are created in the eight years before it). Without it the real clock
    is used, so the same seed gives different dates on different days; pass it
    whenever the output must be reproducible.
    """
    validate_count(count)

    if as_of is not None:
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must be a timezone-aware datetime.")

        created_from, created_to = as_of - timedelta(days=8 * 365), as_of
    else:
        created_from, created_to = "-8y", "now"

    rng = random.Random(seed)
    fake = create_faker(seed)

    merchants = []

    for index in range(1, count + 1):
        geography = rng.choice(GEOGRAPHIES)
        category = rng.choice(MERCHANT_CATEGORIES)
        acquirer = rng.choice(ACQUIRERS)
        gateway = rng.choice(PAYMENT_GATEWAYS)

        created_at = fake.date_time_between(
            start_date=created_from,
            end_date=created_to,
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
