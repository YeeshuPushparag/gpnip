"""Deterministic batch dispute and chargeback generation.

Each selected payment gets one dispute that is walked through its lifecycle:

    opened -> [under review] -> withdrawn
                             -> chargeback initiated -> completed | reversed

All choices are reproducible from ``seed`` and each payment's
``transaction_id``. With ``as_of`` set, the lifecycle stops at that moment, so
a dataset contains disputes still in flight, as a real one would.
"""
import random
from datetime import datetime

from simulation.disputes.engine import (
    advance_dispute,
    get_disputable_amount_minor,
    open_dispute,
)
from simulation.disputes.states import DISPUTE_REASONS
from simulation.transactions.common import validate_probability
from simulation.transactions.payment_summary import summarize_payment
from simulation.transactions.timing import (
    DEFAULT_TIMING,
    LifecycleTiming,
    sample_delay,
)

# Deterministic order so weights line up with reasons.
_REASONS = (
    "FRAUD",
    "PRODUCT_NOT_RECEIVED",
    "NOT_AS_DESCRIBED",
    "DUPLICATE_PROCESSING",
    "CREDIT_NOT_PROCESSED",
    "INCORRECT_AMOUNT",
)
_REASON_WEIGHTS = (3, 3, 2, 1, 1, 1)

assert set(_REASONS) == DISPUTE_REASONS


def generate_disputes(
    payments: list[list[dict]],
    seed: int = 0,
    dispute_probability: float = 0.01,
    partial_probability: float = 0.15,
    review_probability: float = 0.5,
    withdraw_probability: float = 0.15,
    merchant_win_probability: float = 0.3,
    fraud_transaction_ids: set[str] | None = None,
    fraud_dispute_probability: float = 0.6,
    refund_events: list[dict] | None = None,
    as_of: datetime | None = None,
    timing: LifecycleTiming = DEFAULT_TIMING,
) -> list[dict]:
    """
    Generate dispute and chargeback events for a batch of payments.

    payments:
        One list of lifecycle events per payment. Declined and uncaptured
        payments are skipped.
    dispute_probability:
        Chance that a captured payment is disputed.
    partial_probability:
        Chance that only part of the disputable amount is disputed.
    review_probability:
        Chance that a dispute goes through an UNDER_REVIEW step.
    withdraw_probability:
        Chance that a dispute is withdrawn instead of becoming a chargeback.
    merchant_win_probability:
        Chance that a chargeback is reversed in the merchant's favour.
    fraud_transaction_ids:
        Ids of fraudulent payments (from ``inject_fraud`` labels). Cardholders
        notice and dispute these far more often: they are disputed with
        ``fraud_dispute_probability``, always for the full disputable amount
        and always with reason FRAUD. This is how fraud ground truth reaches
        the event stream, as in a real network.
    fraud_dispute_probability:
        Chance that a fraudulent payment is disputed.
    refund_events:
        Refunds already made, so refunded money is not disputed as well.
    as_of:
        When set (timezone-aware), events after this moment are not created.
    timing:
        Source of the delays between steps.

    Returns every dispute event, in creation order.
    """
    for name, value in (
        ("dispute_probability", dispute_probability),
        ("partial_probability", partial_probability),
        ("review_probability", review_probability),
        ("withdraw_probability", withdraw_probability),
        ("merchant_win_probability", merchant_win_probability),
        ("fraud_dispute_probability", fraud_dispute_probability),
    ):
        validate_probability(name, value)

    if not isinstance(payments, list):
        raise ValueError("payments must be a list of event lists.")

    if as_of is not None and (
        not isinstance(as_of, datetime) or as_of.tzinfo is None
    ):
        raise ValueError("as_of must be a timezone-aware datetime.")

    if fraud_transaction_ids is None:
        fraud_transaction_ids = set()

    if not isinstance(fraud_transaction_ids, (set, frozenset)):
        raise ValueError("fraud_transaction_ids must be a set of ids.")

    refunds_by_payment: dict[str, list[dict]] = {}

    for event in refund_events or []:
        refunds_by_payment.setdefault(
            event["payload"]["original_transaction_id"], []
        ).append(event)

    def too_late(event: dict) -> bool:
        return as_of is not None and (
            datetime.fromisoformat(event["event_timestamp"]) > as_of
        )

    dispute_events: list[dict] = []

    for payment in payments:
        if not isinstance(payment, list) or not payment:
            raise ValueError("Each payment must be a non-empty event list.")

        if not any(
            event.get("event_type") == "AUTHORIZATION_APPROVED"
            for event in payment
        ):
            continue

        if summarize_payment(payment)["captured"] == 0:
            continue

        transaction_id = payment[0]["transaction_id"]
        refunds = refunds_by_payment.get(transaction_id)

        disputable_minor = get_disputable_amount_minor(
            payment, refund_events=refunds
        )

        if disputable_minor <= 0:
            continue

        rng = random.Random(f"{seed}:{transaction_id}:dispute-plan")
        is_fraud = transaction_id in fraud_transaction_ids

        if rng.random() >= (
            fraud_dispute_probability if is_fraud else dispute_probability
        ):
            continue

        reason = rng.choices(_REASONS, weights=_REASON_WEIGHTS, k=1)[0]

        amount_minor = (
            rng.randint(1, disputable_minor - 1)
            if disputable_minor > 1 and rng.random() < partial_probability
            else disputable_minor
        )

        if is_fraud:
            reason = "FRAUD"
            amount_minor = disputable_minor

        reviewed = rng.random() < review_probability
        withdrawn = rng.random() < withdraw_probability
        merchant_wins = rng.random() < merchant_win_probability

        def delay(stage: str):
            return sample_delay(transaction_id, stage, seed, timing)

        events = open_dispute(
            payment,
            amount_minor,
            reason=reason,
            refund_events=refunds,
            delay=delay("dispute"),
        )

        if too_late(events[0]):
            continue

        steps = []

        if reviewed:
            steps.append(("UNDER_REVIEW", "dispute_review"))

        if withdrawn:
            steps.append(("WITHDRAWN", "dispute_review"))
        else:
            steps.append(("CHARGEBACK_INITIATED", "chargeback"))
            steps.append(
                (
                    "CHARGEBACK_REVERSED"
                    if merchant_wins
                    else "CHARGEBACK_COMPLETED",
                    "chargeback_resolution",
                )
            )

        for status, stage in steps:
            event = advance_dispute(events, status, delay(stage))

            if too_late(event[0]):
                break

            events.extend(event)

        dispute_events.extend(events)

    return dispute_events
