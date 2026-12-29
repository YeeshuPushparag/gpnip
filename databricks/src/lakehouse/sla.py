"""What the platform promises (service levels), and whether it kept the promise."""

# name: (at most, unit)
TARGETS = {
    "results are ready after the start of the daily job": (15, "minutes"),
    "a new event is in Silver after it was published": (24, "hours"),
    "a live event reaches Databricks": (10, "seconds"),
    "broken events that wait for a repair": (0.1, "percent"),
}


def judge(measured):
    """[(name, measured, target, unit, met)]. Nothing measured means nothing was missed."""
    unknown = set(measured) ^ set(TARGETS)

    if unknown:
        raise ValueError(f"Not the same service levels as in TARGETS: {sorted(unknown)}")

    return [
        (name, None if measured[name] is None else float(measured[name]), float(target), unit,
         measured[name] is None or float(measured[name]) <= target)
        for name, (target, unit) in TARGETS.items()
    ]
