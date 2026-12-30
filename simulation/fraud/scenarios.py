"""Fraud scenario injection with ground-truth labels.

Ordinary generated transactions are independent random purchases, so they hold
no fraud to find. This module adds fraud *cases*, each a small group of
transactions on one victim card that follows a recognisable pattern:

    CARD_TESTING         A burst of tiny e-commerce purchases at one merchant,
                         often followed by one large purchase.
    VELOCITY_BURST       Many mid-to-large purchases across merchants within
                         an hour.
    FOREIGN_HIGH_VALUE   One to three high-value purchases abroad within hours.
    HIGH_VALUE_ANOMALY   One very large purchase in the small hours.

Ground truth is returned separately, as ``fraud_labels`` records. It is
deliberately not part of any payment event: a detector must find fraud from
behaviour alone, and a model must not be trained on a column that gives the
answer. In real networks the truth arrives later, through ``FRAUD`` disputes;
``generate_disputes`` can use these labels to reproduce that.

Run injection straight after transaction generation and before authorization:
it merges, re-sorts and renumbers the transactions (``txn-000000000001``...)
so identifiers stay chronological.
"""
import math
import random
from datetime import datetime, timedelta

from simulation.transactions.common import validate_probability
from simulation.transactions.generator import (
    CATEGORY_AMOUNT_RANGES,
    build_transaction_record,
)

CARD_TESTING = "CARD_TESTING"
VELOCITY_BURST = "VELOCITY_BURST"
FOREIGN_HIGH_VALUE = "FOREIGN_HIGH_VALUE"
HIGH_VALUE_ANOMALY = "HIGH_VALUE_ANOMALY"

FRAUD_SCENARIOS = (
    CARD_TESTING,
    VELOCITY_BURST,
    FOREIGN_HIGH_VALUE,
    HIGH_VALUE_ANOMALY,
)

DEFAULT_SCENARIO_WEIGHTS = {
    CARD_TESTING: 3,
    VELOCITY_BURST: 2,
    FOREIGN_HIGH_VALUE: 3,
    HIGH_VALUE_ANOMALY: 2,
}

HIGH_VALUE_CATEGORIES = ("ELECTRONICS", "AIRLINES", "DEPARTMENT_STORE")

# The longest any case can run, so a case always fits inside the data window.
_MAX_CASE_SPAN = timedelta(hours=3)


class _Context:
    """Indexes the entities that scenarios draw from."""

    def __init__(self, cards, merchants, terminals, first, last):
        self.first = first
        self.last = last

        active_merchants = {
            m["merchant_id"]: m
            for m in merchants
            if m["merchant_status"] == "ACTIVE"
        }

        self.terminals_by_merchant: dict[str, list[dict]] = {}

        for terminal in terminals:
            if (
                terminal["terminal_status"] == "ACTIVE"
                and terminal["merchant_id"] in active_merchants
            ):
                self.terminals_by_merchant.setdefault(
                    terminal["merchant_id"], []
                ).append(terminal)

        self.cards = [c for c in cards if c["card_status"] == "ACTIVE"]
        self.merchants = [
            m for m in active_merchants.values()
            if m["merchant_id"] in self.terminals_by_merchant
        ]

        self.ecommerce_merchants = [
            m for m in self.merchants
            if any(
                t["terminal_type"] == "ECOMMERCE"
                for t in self.terminals_by_merchant[m["merchant_id"]]
            )
        ]

    def terminal_for(self, merchant, rng, ecommerce=False) -> dict:
        terminals = self.terminals_by_merchant[merchant["merchant_id"]]

        if ecommerce:
            terminals = [
                t for t in terminals if t["terminal_type"] == "ECOMMERCE"
            ]

        return rng.choice(terminals)

    def foreign(self, merchants, card) -> list[dict]:
        return [
            m for m in merchants
            if m["country_code"] != card["issuing_country_code"]
        ]

    def high_value(self, merchants) -> list[dict]:
        return [
            m for m in merchants
            if m["merchant_category"] in HIGH_VALUE_CATEGORIES
        ]

    def available(self) -> list[str]:
        """Scenarios the supplied entities can support."""
        if not self.cards or not self.merchants:
            return []

        available = [VELOCITY_BURST, HIGH_VALUE_ANOMALY]

        if self.ecommerce_merchants:
            available.append(CARD_TESTING)

        if any(self.foreign(self.merchants, card) for card in self.cards):
            available.append(FOREIGN_HIGH_VALUE)

        return [s for s in FRAUD_SCENARIOS if s in available]


def _amount_between(rng, category, low_fraction, high_fraction) -> int:
    low, high = CATEGORY_AMOUNT_RANGES[category]
    span = high - low

    return rng.randint(
        low + int(span * low_fraction), low + int(span * high_fraction)
    )


def _card_testing(ctx, card, start, rng):
    merchants = ctx.foreign(ctx.ecommerce_merchants, card) or (
        ctx.ecommerce_merchants
    )
    merchant = rng.choice(merchants)
    terminal = ctx.terminal_for(merchant, rng, ecommerce=True)

    rows = []
    moment = start

    for _ in range(rng.randint(4, 10)):
        rows.append((moment, merchant, terminal, rng.randint(100, 500)))
        moment += timedelta(seconds=rng.randint(5, 90))

    cash_out = ctx.high_value(ctx.ecommerce_merchants)

    if cash_out and rng.random() < 0.6:
        target = rng.choice(cash_out)
        rows.append((
            moment + timedelta(minutes=rng.randint(1, 15)),
            target,
            ctx.terminal_for(target, rng, ecommerce=True),
            _amount_between(rng, target["merchant_category"], 0.5, 1.0),
        ))

    return rows


def _velocity_burst(ctx, card, start, rng):
    rows = []
    moment = start
    gap_ceiling = max(1, int(timedelta(minutes=55).total_seconds() / 11))

    for _ in range(rng.randint(5, 12)):
        merchant = rng.choice(ctx.merchants)
        rows.append((
            moment,
            merchant,
            ctx.terminal_for(merchant, rng),
            _amount_between(rng, merchant["merchant_category"], 0.5, 1.0),
        ))
        moment += timedelta(seconds=rng.randint(30, gap_ceiling))

    return rows


def _foreign_high_value(ctx, card, start, rng):
    foreign = ctx.foreign(ctx.merchants, card)
    merchants = ctx.high_value(foreign) or foreign

    rows = []
    moment = start

    for _ in range(rng.randint(1, 3)):
        merchant = rng.choice(merchants)
        rows.append((
            moment,
            merchant,
            ctx.terminal_for(merchant, rng),
            _amount_between(rng, merchant["merchant_category"], 0.7, 1.0),
        ))
        moment += timedelta(minutes=rng.randint(5, 40))

    return rows


def _high_value_anomaly(ctx, card, start, rng):
    merchants = ctx.high_value(ctx.merchants) or ctx.merchants
    merchant = rng.choice(merchants)

    night = start.replace(
        hour=rng.randint(1, 4),
        minute=rng.randint(0, 59),
        second=rng.randint(0, 59),
        microsecond=0,
    )

    # Stay inside the data window: use the neighbouring night if needed.
    if night > ctx.last:
        night -= timedelta(days=1)
    elif night < ctx.first:
        night += timedelta(days=1)

    if not ctx.first <= night <= ctx.last:
        night = start

    return [(
        night,
        merchant,
        ctx.terminal_for(merchant, rng),
        _amount_between(rng, merchant["merchant_category"], 0.9, 1.0),
    )]


_BUILDERS = {
    CARD_TESTING: _card_testing,
    VELOCITY_BURST: _velocity_burst,
    FOREIGN_HIGH_VALUE: _foreign_high_value,
    HIGH_VALUE_ANOMALY: _high_value_anomaly,
}


def build_context(cards, merchants, terminals, first, last) -> _Context:
    """The active cards, shops and terminals that cases are built from."""
    return _Context(cards, merchants, terminals, first, last)


def build_case(scenario: str, context: _Context, card: dict, start, rng):
    """
    One attack on one card, from ``start`` on: a list of
    ``(moment, merchant, terminal, amount_minor)`` in the order they happen.
    """
    return _BUILDERS[scenario](context, card, start, rng)


def inject_fraud(
    transactions: list[dict],
    cards: list[dict],
    merchants: list[dict],
    terminals: list[dict],
    seed: int = 0,
    fraud_rate: float = 0.01,
    scenario_weights: dict[str, float] | None = None,
) -> tuple[list[dict], list[dict]]:
    """
    Add fraud cases to a batch of generated transactions.

    transactions:
        Output of ``generate_transactions``. They are kept; the fraudulent ones
        are added around them.
    fraud_rate:
        Target share of fraudulent transactions in the result. Whole cases are
        added until the target is met, so the actual share is slightly above it.
    scenario_weights:
        Relative weight per scenario name; scenarios missing from it are not
        used. Defaults to ``DEFAULT_SCENARIO_WEIGHTS``. Scenarios the supplied
        entities cannot support are skipped.

    Returns ``(transactions, fraud_labels)``. Transactions are chronological and
    renumbered. ``fraud_labels`` holds one record per transaction:
    ``transaction_id``, ``is_fraud``, ``fraud_scenario`` and ``fraud_case_id``.
    """
    if not isinstance(transactions, list) or not transactions:
        raise ValueError("transactions must be a non-empty list.")

    validate_probability("fraud_rate", fraud_rate)

    if fraud_rate >= 1:
        raise ValueError("fraud_rate must be less than 1.")

    weights = dict(
        DEFAULT_SCENARIO_WEIGHTS if scenario_weights is None
        else scenario_weights
    )

    for name, weight in weights.items():
        if name not in FRAUD_SCENARIOS:
            raise ValueError(
                f"Unknown fraud scenario {name!r}; "
                f"expected one of {list(FRAUD_SCENARIOS)}."
            )

        if (
            isinstance(weight, bool)
            or not isinstance(weight, (int, float))
            or weight < 0
        ):
            raise ValueError("Scenario weights must be non-negative numbers.")

    timestamps = [
        datetime.fromisoformat(t["transaction_timestamp"])
        for t in transactions
    ]
    first, last = min(timestamps), max(timestamps)

    legit_count = len(transactions)
    target = math.ceil(fraud_rate * legit_count / (1 - fraud_rate) - 1e-9)

    # (timestamp, fields, scenario, case_id); legit rows keep input order.
    rows = [
        (stamp, {k: v for k, v in t.items() if k != "transaction_id"},
         None, None)
        for stamp, t in zip(timestamps, transactions)
    ]

    if target > 0:
        ctx = _Context(cards, merchants, terminals, first, last)

        usable = [
            s for s in ctx.available() if weights.get(s, 0) > 0
        ]

        if not usable:
            raise ValueError(
                "No fraud scenario can be built from the supplied entities."
            )

        if last - first < _MAX_CASE_SPAN:
            raise ValueError(
                "Transactions must span at least three hours to inject fraud."
            )

        rng = random.Random(f"{seed}:fraud-injection")
        customer_by_card = {c["card_id"]: c["customer_id"] for c in cards}
        scenario_weights_list = [weights[s] for s in usable]

        fraud_count = 0
        case_number = 0

        while fraud_count < target:
            case_number += 1
            case_id = f"fraud-case-{case_number:05d}"

            scenario = rng.choices(usable, weights=scenario_weights_list)[0]
            card = rng.choice(ctx.cards)

            window = (last - _MAX_CASE_SPAN - first).total_seconds()
            start = first + timedelta(seconds=rng.uniform(0, window))

            for moment, merchant, terminal, amount in _BUILDERS[scenario](
                ctx, card, start, rng
            ):
                rows.append((
                    moment,
                    build_transaction_record(
                        customer_by_card[card["card_id"]],
                        card,
                        merchant,
                        terminal,
                        amount,
                        moment,
                    ),
                    scenario,
                    case_id,
                ))
                fraud_count += 1

    # Chronological and stable, so equal timestamps keep their input order.
    rows.sort(key=lambda row: row[0])

    result = []
    labels = []

    for index, (_, fields, scenario, case_id) in enumerate(rows, start=1):
        transaction_id = f"txn-{index:012d}"

        result.append({"transaction_id": transaction_id, **fields})
        labels.append({
            "transaction_id": transaction_id,
            "is_fraud": scenario is not None,
            "fraud_scenario": scenario,
            "fraud_case_id": case_id,
        })

    return result, labels
