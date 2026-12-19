
import random
from datetime import timezone

from simulation.entities.generation import create_faker, validate_count
from simulation.entities.reference_data import GEOGRAPHIES


def generate_customers(count: int, seed: int = 42) -> list[dict]:
    validate_count(count)

    rng = random.Random(seed)
    fake = create_faker(seed)

    customers = []

    for index in range(1, count + 1):
        geography = rng.choice(GEOGRAPHIES)

        created_at = fake.date_time_between(
            start_date="-5y",
            end_date="now",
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
