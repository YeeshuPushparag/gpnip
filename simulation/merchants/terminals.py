
import random

from simulation.entities.generation import validate_count


def generate_merchant_terminals(
    merchants: list[dict],
    min_terminals: int = 1,
    max_terminals: int = 4,
    seed: int = 42,
) -> list[dict]:

    validate_count(min_terminals)
    validate_count(max_terminals)

    if min_terminals < 1:
        raise ValueError("min_terminals must be at least 1.")

    if max_terminals < min_terminals:
        raise ValueError(
            "max_terminals cannot be less than min_terminals."
        )

    rng = random.Random(seed)
    terminals = []

    terminal_number = 1

    for merchant in merchants:
        terminal_count = rng.randint(
            min_terminals,
            max_terminals,
        )

        for _ in range(terminal_count):
            terminal_type = rng.choices(
                ["POS", "ECOMMERCE", "MOBILE"],
                weights=[60, 25, 15],
                k=1,
            )[0]

            terminals.append({
                "terminal_id": f"term-{terminal_number:010d}",
                "merchant_id": merchant["merchant_id"],
                "acquirer_id": merchant["acquirer_id"],
                "gateway_id": merchant["gateway_id"],
                "terminal_type": terminal_type,
                "terminal_status": rng.choices(
                    ["ACTIVE", "INACTIVE"],
                    weights=[98, 2],
                    k=1,
                )[0],
                "country_code": merchant["country_code"],
                "city": merchant["city"],
            })

            terminal_number += 1

    return terminals
