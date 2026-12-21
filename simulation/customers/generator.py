
import random
from datetime import datetime, timedelta, timezone

from simulation.entities.generation import create_faker, validate_count
from simulation.entities.reference_data import GEOGRAPHIES


def generate_customers(
    count: int,
    seed: int = 42,
    as_of: datetime | None = None,
) -> list[dict]:
    """
    Generate synthetic customers.

    ``as_of`` is the reference time for account creation dates. Pass a fixed,
    timezone-aware value for fully reproducible output; it defaults to now.
    """
    validate_count(count)

    if as_of is None:
        as_of = datetime.now(timezone.utc)

    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be a timezone-aware datetime.")

    as_of = as_of.astimezone(timezone.utc)
    start_date = as_of - timedelta(days=5 * 365)

    rng = random.Random(seed)
    fake = create_faker(seed)

    customers = []

    for index in range(1, count + 1):
        geography = rng.choice(GEOGRAPHIES)

        created_at = fake.date_time_between(
            start_date=start_date,
            end_date=as_of,
            tzinfo=timezone.utc,
        )

        first_name = fake.first_name()
        last_name = fake.last_name()

        customers.append({
            "customer_id": f"cust-{index:09d}",
            "first_name": first_name,
            "last_name": last_name,
            "email": (
                f"customer{index:09d}@example.test"
            ),
            "phone": fake.phone_number(),
            "country_code": geography["country_code"],
            "country": geography["country"],
            "city": rng.choice(geography["cities"]),
            "customer_segment": rng.choices(
                ["STANDARD", "PREMIUM", "BUSINESS"],
                weights=[75, 20, 5],
                k=1,
            )[0],
            "customer_status": rng.choices(
                ["ACTIVE", "INACTIVE", "BLOCKED"],
                weights=[94, 4, 2],
                k=1,
            )[0],
            "created_at": created_at.isoformat(),
        })

    return customers
