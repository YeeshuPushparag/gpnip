"""Deterministic batch reversal generation.

Decides which approved payments release some or all of their authorization:

* A payment that was authorized but never captured may be cancelled.
* A payment that was only partly captured may have its remaining hold
  released.
* A fully captured payment has nothing left to reverse and is skipped.

All choices are reproducible from ``seed`` and each payment's
``transaction_id``.
"""
import random
from datetime import timedelta

from simulation.reversals.engine import (
    create_reversal,
    get_reversible_amount_minor,
)
from simulation.transactions.common import validate_probability
from simulation.transactions.payment_summary import summarize_payment
from simulation.transactions.timing import (
    DEFAULT_TIMING,
    LifecycleTiming,
    sample_delay,
)

CANCELLATION_REASONS = (
    "CUSTOMER_CANCELLED",
    "MERCHANT_CANCELLED",
    "TIMEOUT",
    "PROCESSING_ERROR",
)
CANCELLATION_WEIGHTS = (5, 2, 2, 1)


def generate_reversals(
    payments: list[list[dict]],
    seed: int = 0,
    cancel_probability: float = 0.03,
    release_probability: float = 0.5,
    partial_probability: float = 0.2,
    timing: LifecycleTiming = DEFAULT_TIMING,
) -> list[dict]:
    """
    Generate reversal events for a batch of payments.

    payments:
        One list of lifecycle events per payment. Declined payments and fully
        captured payments are skipped.
    cancel_probability:
        Chance that an authorized but uncaptured payment is cancelled.
    release_probability:
        Chance that the remaining hold of a partly captured payment is
        released.
    partial_probability:
        Chance that only part of the reversible amount is released.
    timing:
        Source of the delay between the payment and its reversal.

    Returns every reversal event, in creation order.
    """
    for name, value in (
        ("cancel_probability", cancel_probability),
        ("release_probability", release_probability),
        ("partial_probability", partial_probability),
    ):
        validate_probability(name, value)

    if not isinstance(payments, list):
        raise ValueError("payments must be a list of event lists.")

    reversal_events: list[dict] = []

    for payment in payments:
        if not isinstance(payment, list) or not payment:
            raise ValueError("Each payment must be a non-empty event list.")

        if not any(
            event.get("event_type") == "AUTHORIZATION_APPROVED"
            for event in payment
        ):
            continue

        reversible_minor = get_reversible_amount_minor(payment)

        if reversible_minor <= 0:
            continue

        transaction_id = payment[0]["transaction_id"]
        rng = random.Random(f"{seed}:{transaction_id}:reversal-plan")

        never_captured = summarize_payment(payment)["captured"] == 0

        probability = (
            cancel_probability if never_captured else release_probability
        )

        if rng.random() >= probability:
            continue

        if never_captured:
            reason = rng.choices(
                CANCELLATION_REASONS, weights=CANCELLATION_WEIGHTS, k=1
            )[0]
        else:
            reason = "ORDER_PARTIALLY_FULFILLED"

        partial = (
            reversible_minor > 1 and rng.random() < partial_probability
        )

        amount_minor = (
            rng.randint(1, reversible_minor - 1)
            if partial
            else reversible_minor
        )

        reversal_events.extend(
            create_reversal(
                payment,
                reversal_amount_minor=amount_minor,
                reason=reason,
                delay=sample_delay(transaction_id, "reversal", seed, timing),
                processing_delay=timedelta(seconds=rng.randint(1, 60)),
            )
        )

    return reversal_events
