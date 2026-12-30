"""A pool of payment cases that have no time yet.

A case is what happens to one card in one go: one honest payment, an honest
shopping trip of a few payments, or one attack with all its payments. A case
keeps only the gaps between its records, in seconds. Whoever takes it from the
pool gives it a start time (``stamp``), and every time in it follows from that.

Every step of a payment is decided when the pool is built (OTP, approval,
capture, clearing, settlement, refund, dispute), by the same code and fraud
patterns as the history. No record says whether a payment is fraud: the answers
are returned apart, as labels. The cases are shuffled, so reading the pool from
the front picks them at random, each once.
"""
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from simulation.driver.config import RunConfig
from simulation.driver.domains import domain_of
from simulation.driver.pipeline import complete_lifecycles, renumber
from simulation.driver.validation import validate_run
from simulation.fraud import scenarios
from simulation.transactions.common import validate_probability
from simulation.transactions.generator import (
    CATEGORY_AMOUNT_RANGES,
    build_transaction_record,
    generate_transactions,
)

# Pool N is batch N in the ids and in labels/; the history counts below this.
FIRST_POOL = 1001
LAST_POOL = 999_999

# Share of the fraudulent payments, as they come out in the history.
FRAUD_SPLIT = {
    scenarios.CARD_TESTING: 0.46,
    scenarios.VELOCITY_BURST: 0.37,
    scenarios.FOREIGN_HIGH_VALUE: 0.13,
    scenarios.HIGH_VALUE_ANOMALY: 0.04,
}

# A case of this pattern may only start in these hours (UTC, the end excluded).
NIGHT_SCENARIO = scenarios.HIGH_VALUE_ANOMALY
NIGHT_HOURS = (1, 5)

# A shopping trip: how many payments, how often each size, seconds between two.
TRIP_SIZES = (2, 3, 4, 5)
TRIP_SIZE_WEIGHTS = (5, 3, 2, 1)
TRIP_GAP_SECONDS = (120, 1200)
DOMESTIC_PROBABILITY = 0.92

# Times in a stored record are {TIME_KEY: seconds after the start of the case}.
TIME_KEY = "$after"
TIME_FIELDS = frozenset({
    "transaction_timestamp", "event_timestamp", "settlement_timestamp",
})


@dataclass(frozen=True)
class PoolConfig:
    number: int = FIRST_POOL
    payments: int = 100_000
    fraud_share: float = 0.01
    # Share of the honest payments that belong to a shopping trip.
    trip_share: float = 0.10
    seed: int = 42
    run: RunConfig = field(default_factory=RunConfig)

    def __post_init__(self) -> None:
        for name in ("number", "payments", "seed"):
            value = getattr(self, name)

            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer.")

        if not FIRST_POOL <= self.number <= LAST_POOL:
            raise ValueError(
                f"number must be from {FIRST_POOL} to {LAST_POOL}.")

        if self.payments <= 0:
            raise ValueError("payments must be positive.")

        validate_probability("fraud_share", self.fraud_share)
        validate_probability("trip_share", self.trip_share)

        if self.fraud_share >= 1:
            raise ValueError("fraud_share must be less than 1.")

    def run_config(self) -> RunConfig:
        """The settings of the run behind this pool: its own batch and seed."""
        return RunConfig(
            transactions=self.payments,
            batch=self.number,
            seed=self.seed + self.number - 1,
            as_of=self.run.as_of,
            uncaptured_probability=self.run.uncaptured_probability,
            partial_capture_probability=self.run.partial_capture_probability,
            fraud=self.run.fraud,
            authentication=self.run.authentication,
            timing=self.run.timing,
        )


def _fraud_cases(context, customers_by_card, config, run, rng) -> list[dict]:
    """Attack cases until each pattern has its share of the fraud payments."""
    wanted = round(config.payments * config.fraud_share)
    available = context.available()
    last = run.as_of - timedelta(hours=3)
    window = (last - context.first).total_seconds()
    cases = []

    for scenario, share in FRAUD_SPLIT.items():
        quota = round(wanted * share)

        if quota and scenario not in available:
            raise ValueError(
                f"The world cannot support the pattern {scenario}.")

        made = 0

        while made < quota:
            card = rng.choice(context.cards)
            start = context.first + timedelta(seconds=rng.uniform(0, window))
            rows = scenarios.build_case(scenario, context, card, start, rng)
            made += len(rows)
            cases.append({
                "scenario": scenario,
                "transactions": [
                    build_transaction_record(
                        customers_by_card[card["card_id"]], card, merchant,
                        terminal, amount, moment,
                    )
                    for moment, merchant, terminal, amount in rows
                ],
            })

    return cases


def _trip_sizes(payments: int, rng) -> list[int]:
    """Sizes of the shopping trips, together exactly ``payments`` (or none)."""
    sizes = []
    left = payments

    while left >= min(TRIP_SIZES):
        size = min(rng.choices(TRIP_SIZES, TRIP_SIZE_WEIGHTS)[0], left)
        sizes.append(size)
        left -= size

    return sizes


def _continue_trip(context, merchants_by_country, card, home, first, size, rng):
    """The later payments of a trip: same card, other shops, minutes apart."""
    moment = datetime.fromisoformat(first["transaction_timestamp"])
    nearby = merchants_by_country.get(home) or context.merchants
    rows = []

    for _ in range(size - 1):
        moment += timedelta(seconds=rng.randint(*TRIP_GAP_SECONDS))
        merchants = (
            nearby if rng.random() < DOMESTIC_PROBABILITY
            else context.merchants
        )
        merchant = rng.choice(merchants)
        low, high = CATEGORY_AMOUNT_RANGES[merchant["merchant_category"]]
        rows.append(build_transaction_record(
            first["customer_id"], card, merchant,
            context.terminal_for(merchant, rng),
            rng.randint(low, high), moment,
        ))

    return rows


def _honest_cases(world, context, config, run, count, rng) -> list[dict]:
    """``count`` honest payments: most of them alone, some in shopping trips."""
    if count <= 0:
        return []

    sizes = _trip_sizes(round(count * config.trip_share), rng)
    starts = count - sum(sizes) + len(sizes)

    drafted = generate_transactions(
        starts, world["customers"], world["cards"], world["merchants"],
        world["terminals"], seed=run.seed, as_of=run.as_of,
    )
    records = [
        {k: v for k, v in record.items() if k != "transaction_id"}
        for record in drafted
    ]
    rng.shuffle(records)

    cards = {card["card_id"]: card for card in context.cards}
    homes = {c["customer_id"]: c["country_code"] for c in world["customers"]}
    merchants_by_country: dict[str, list[dict]] = {}

    for merchant in context.merchants:
        merchants_by_country.setdefault(
            merchant["country_code"], []).append(merchant)

    cases = []

    for index, record in enumerate(records):
        transactions = [record]

        if index < len(sizes):
            transactions += _continue_trip(
                context, merchants_by_country, cards[record["card_id"]],
                homes[record["customer_id"]], record, sizes[index], rng,
            )

        cases.append({"scenario": None, "transactions": transactions})

    return cases


def _relative(value, start: datetime, name: str = ""):
    """Replace every time by its distance from the start of the case."""
    if isinstance(value, dict):
        return {k: _relative(v, start, k) for k, v in value.items()}

    if name in TIME_FIELDS:
        passed = datetime.fromisoformat(value) - start
        return {TIME_KEY: passed.total_seconds()}

    return value


def _absolute(value, start: datetime):
    if not isinstance(value, dict):
        return value

    if TIME_KEY in value:
        return (start + timedelta(seconds=value[TIME_KEY])).isoformat()

    return {k: _absolute(v, start) for k, v in value.items()}


def may_start(case: dict, moment: datetime) -> bool:
    """Whether this case may begin at ``moment`` (some belong to the night)."""
    hours = case["utc_hours"]

    if hours is None:
        return True

    return hours[0] <= moment.astimezone(timezone.utc).hour < hours[1]


def stamp(case: dict, start: datetime) -> list[tuple[datetime, str, dict]]:
    """
    Give a case its time: ``(due, domain, record)`` for each of its records,
    in the order they happen. ``due`` is when the record exists in real life.
    """
    if start.utcoffset() is None:
        raise ValueError("start must be a timezone-aware datetime.")

    start = start.astimezone(timezone.utc)

    return [
        (start + timedelta(seconds=after), domain, _absolute(record, start))
        for after, domain, record in case["records"]
    ]


def build_pool(world: dict[str, list], config: PoolConfig,
               schema_sample_rate: float = 0.02) -> dict:
    """
    Build one pool. Returns ``cases`` (shuffled), ``labels`` (one per payment)
    and ``summary``. Raises ValueError if a record breaks the event contract.
    """
    run = config.run_config()
    rng = random.Random(f"{run.seed}:pool")
    first = run.as_of - timedelta(days=90)
    context = scenarios.build_context(
        world["cards"], world["merchants"], world["terminals"],
        first, run.as_of,
    )

    if not context.cards or not context.merchants:
        raise ValueError("The world has no active cards or merchants.")

    customers_by_card = {c["card_id"]: c["customer_id"] for c in world["cards"]}
    attacks = _fraud_cases(context, customers_by_card, config, run, rng)
    fraud_payments = sum(len(case["transactions"]) for case in attacks)
    cases = attacks + _honest_cases(
        world, context, config, run, config.payments - fraud_payments, rng)

    # Temporary ids, only to number the payments and fraud cases of this pool.
    transactions, labels, owners = [], [], []
    case_number = 0

    for index, case in enumerate(cases):
        if case["scenario"]:
            case_number += 1

        for record in case["transactions"]:
            transaction_id = f"txn-{len(transactions) + 1:012d}"
            transactions.append({"transaction_id": transaction_id, **record})
            labels.append({
                "transaction_id": transaction_id,
                "is_fraud": case["scenario"] is not None,
                "fraud_scenario": case["scenario"],
                "fraud_case_id": (
                    f"fraud-case-{case_number:05d}"
                    if case["scenario"] else None),
            })
            owners.append(index)

    transactions, labels = renumber(transactions, labels, config.number)
    # Renumbering keeps the order, so the owners still line up.
    case_of = {
        transaction["transaction_id"]: owner
        for transaction, owner in zip(transactions, owners)
    }

    result = complete_lifecycles(transactions, labels, run)

    # Live payments carry no ready-made fraud signals: finding fraud is the
    # job of whoever receives them.
    events = [
        event for event in result["events"]
        if domain_of(event["event_type"]) != "fraud-signals"
    ]
    validation = validate_run(events, schema_sample_rate)

    records: list[list] = [[] for _ in cases]
    starts: list = [None] * len(cases)

    for transaction in transactions:
        index = case_of[transaction["transaction_id"]]
        moment = datetime.fromisoformat(transaction["transaction_timestamp"])
        records[index].append((moment, "transactions", transaction))
        starts[index] = min(starts[index] or moment, moment)

    for event in events:
        # A refund or dispute belongs to the case of its purchase.
        owner = case_of.get(event["transaction_id"])

        if owner is None:
            owner = case_of[event["payload"]["original_transaction_id"]]

        moment = datetime.fromisoformat(event["event_timestamp"])
        records[owner].append((moment, domain_of(event["event_type"]), event))

    order = list(range(len(cases)))
    rng.shuffle(order)
    pool = []

    for position, index in enumerate(order, start=1):
        start = starts[index]
        records[index].sort(key=lambda row: row[0])
        pool.append({
            "case_id": f"p{config.number}-{position:07d}",
            "utc_hours": (
                list(NIGHT_HOURS)
                if cases[index]["scenario"] == NIGHT_SCENARIO else None),
            "records": [
                [(moment - start).total_seconds(), domain,
                 _relative(record, start)]
                for moment, domain, record in records[index]
            ],
        })

    by_scenario: dict[str, int] = {}

    for label in labels:
        if label["is_fraud"]:
            name = label["fraud_scenario"]
            by_scenario[name] = by_scenario.get(name, 0) + 1

    return {
        "cases": pool,
        "labels": labels,
        "summary": {
            "number": config.number,
            "seed": run.seed,
            "payments": len(transactions),
            "cases": len(pool),
            "fraud_payments": sum(by_scenario.values()),
            "fraud_by_scenario": dict(sorted(by_scenario.items())),
            "events": len(events),
            "validation": validation,
        },
    }
