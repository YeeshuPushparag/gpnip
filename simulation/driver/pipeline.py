"""End-to-end simulation of one batch of transactions.

Stages, in order:

  1. transactions, then injected fraud (and its ground-truth labels)
  2. fraud scoring
  3. authentication decisions and challenge events
  4. authorization decisions
  5. capture, clearing and settlement of approved payments
  6. refunds, reversals, disputes and chargebacks
  7. fraud signals

Everything is deterministic for a given world and ``RunConfig``. Labels are
returned separately and never appear in any event.

Event timestamps run past ``as_of`` when a lifecycle does (settlement, refunds
and chargebacks happen days or weeks after the purchase); lifecycles are always
complete rather than cut off at ``as_of``.
"""
import random

from simulation.authentication.generator import generate_authentication
from simulation.authorization.engine import authorize_transactions
from simulation.capture.engine import capture_transaction
from simulation.clearing.engine import clear_capture
from simulation.disputes.generator import generate_disputes
from simulation.driver.config import RunConfig
from simulation.fraud.detector import score_transactions
from simulation.fraud.scenarios import inject_fraud
from simulation.fraud.signals import generate_fraud_signals
from simulation.refunds.generator import generate_refunds
from simulation.reversals.generator import generate_reversals
from simulation.settlement.engine import settle_clearing
from simulation.transactions.common import parse_timestamp
from simulation.transactions.generator import generate_transactions
from simulation.transactions.timing import sample_delay


def renumber(
    transactions: list[dict], labels: list[dict], batch: int
) -> tuple[list[dict], list[dict]]:
    """
    Give transactions batch-unique ids (``txn-b002-000000001``) and fraud cases
    batch-unique ids, so several batches can share one dataset.
    """
    mapping = {
        t["transaction_id"]: f"txn-b{batch:03d}-{index:09d}"
        for index, t in enumerate(transactions, start=1)
    }

    new_transactions = [
        {**t, "transaction_id": mapping[t["transaction_id"]]}
        for t in transactions
    ]

    new_labels = []

    for label in labels:
        case = label["fraud_case_id"]

        new_labels.append({
            **label,
            "transaction_id": mapping[label["transaction_id"]],
            "fraud_case_id": (
                None if case is None
                else case.replace("fraud-case-", f"fraud-case-b{batch:03d}-")
            ),
        })

    return new_transactions, new_labels


def _complete_payment(
    transaction: dict, pre_events: list[dict], authorization: dict,
    config: RunConfig,
) -> list[dict]:
    """The events of one payment: authentication, authorization, then
    capture, clearing and settlement when it was approved and captured."""
    events = [*pre_events, authorization]

    if authorization["event_type"] != "AUTHORIZATION_APPROVED":
        return events

    transaction_id = transaction["transaction_id"]
    rng = random.Random(f"{config.seed}:{transaction_id}:capture-plan")
    draw = rng.random()

    if draw < config.uncaptured_probability:
        return events

    amount_minor = None

    if (
        draw < config.uncaptured_probability + config.partial_capture_probability
        and transaction["amount_minor"] > 1
    ):
        amount_minor = max(
            1, int(transaction["amount_minor"] * rng.uniform(0.3, 0.9))
        )

    def delay(stage: str):
        return sample_delay(transaction_id, stage, config.seed, config.timing)

    capture = capture_transaction(
        transaction, authorization,
        capture_amount_minor=amount_minor, delay=delay("capture"),
    )
    clearing = clear_capture(capture, delay("clearing"))
    settlement = settle_clearing(clearing, delay("settlement"))

    return [*events, capture, clearing, settlement]


def run_pipeline(world: dict[str, list], config: RunConfig = RunConfig()) -> dict:
    """
    Simulate one batch. Returns a dict with:

    transactions, labels, assessments, decisions, authorizations,
    payments (event lists), refund_events, reversal_events, dispute_events,
    signal_events and events (all of them, in time order).
    """
    transactions = generate_transactions(
        config.transactions,
        world["customers"], world["cards"],
        world["merchants"], world["terminals"],
        seed=config.seed, as_of=config.as_of,
    )

    transactions, labels = inject_fraud(
        transactions,
        world["cards"], world["merchants"], world["terminals"],
        seed=config.seed, fraud_rate=config.fraud_rate,
    )

    transactions, labels = renumber(transactions, labels, config.batch)

    return complete_lifecycles(transactions, labels, config)


def complete_lifecycles(
    transactions: list[dict], labels: list[dict], config: RunConfig
) -> dict:
    """
    Stages 2 to 7 for transactions that exist already, with their ids and
    times. The payment pool builds its own transactions and continues here, so
    its payments are scored, challenged and approved like any other.
    """
    assessments = score_transactions(transactions, config.fraud)

    decisions, auth_events = generate_authentication(
        transactions, assessments, config.seed,
        config.authentication, config.timing,
    )

    authorizations = authorize_transactions(
        transactions,
        authentication_decisions=decisions,
        authentication_events=auth_events,
    )

    payments = [
        _complete_payment(
            transaction, auth_events.get(transaction["transaction_id"], []),
            authorization, config,
        )
        for transaction, authorization in zip(transactions, authorizations)
    ]

    fraud_ids = {l["transaction_id"] for l in labels if l["is_fraud"]}

    refund_events = generate_refunds(
        payments, config.seed, timing=config.timing
    )
    reversal_events = generate_reversals(
        payments, config.seed, timing=config.timing
    )
    dispute_events = generate_disputes(
        payments, config.seed,
        fraud_transaction_ids=fraud_ids,
        refund_events=refund_events,
        timing=config.timing,
    )
    signal_events = generate_fraud_signals(
        payments, assessments, config.seed, config.timing
    )

    events = [
        event
        for payment in payments
        for event in payment
    ] + refund_events + reversal_events + dispute_events + signal_events

    events.sort(key=lambda e: (
        parse_timestamp(e["event_timestamp"], "event_timestamp"),
        e["transaction_id"],
        e["event_sequence"],
    ))

    return {
        "transactions": transactions,
        "labels": labels,
        "assessments": assessments,
        "decisions": decisions,
        "authorizations": authorizations,
        "payments": payments,
        "refund_events": refund_events,
        "reversal_events": reversal_events,
        "dispute_events": dispute_events,
        "signal_events": signal_events,
        "events": events,
    }
