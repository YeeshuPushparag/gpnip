"""Deterministic batch refund generation.

Given the lifecycle events of many payments, decide which ones are refunded,
whether the refund is full or partial, whether a second refund follows, and
whether a refund fails. All choices are reproducible from ``seed`` and each
payment's ``transaction_id``.
"""
import random
from datetime import timedelta

from simulation.refunds.engine import (
    FAILURE_REASONS,
    create_refund,
    get_refundable_amount_minor,
)
from simulation.transactions.timing import (
    DEFAULT_TIMING,
    LifecycleTiming,
    sample_delay,
)


def _validate_probability(name: str, value: float) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not 0.0 <= value <= 1.0
    ):
        raise ValueError(f"{name} must be between 0 and 1.")


def _is_refundable(events: list[dict]) -> bool:
    types = {event.get("event_type") for event in events}

    return "AUTHORIZATION_APPROVED" in types and "CAPTURE_COMPLETED" in types


def generate_refunds(
    payments: list[list[dict]],
    seed: int = 0,
    refund_probability: float = 0.05,
    partial_probability: float = 0.4,
    second_refund_probability: float = 0.25,
    failure_probability: float = 0.03,
    timing: LifecycleTiming = DEFAULT_TIMING,
) -> list[dict]:
    """
    Generate refund events for a batch of payments.

    payments:
        One list of lifecycle events per payment. Declined or uncaptured
        payments are skipped.
    refund_probability:
        Chance that a refundable payment is refunded at all.
    partial_probability:
        Chance that a refund covers only part of the refundable amount.
    second_refund_probability:
        After a partial refund completes, the chance of a second refund.
    failure_probability:
        Chance that a refund fails (a failed refund does not use up the
        refundable amount).
    timing:
        Source of the delay between the payment and its refund.

    Returns every refund event, in creation order.
    """
    for name, value in (
        ("refund_probability", refund_probability),
        ("partial_probability", partial_probability),
        ("second_refund_probability", second_refund_probability),
        ("failure_probability", failure_probability),
    ):
        _validate_probability(name, value)

    if not isinstance(payments, list):
        raise ValueError("payments must be a list of event lists.")

    refund_events: list[dict] = []

    for payment in payments:
        if not isinstance(payment, list) or not payment:
            raise ValueError("Each payment must be a non-empty event list.")

        if not _is_refundable(payment):
            continue

        transaction_id = payment[0]["transaction_id"]
        rng = random.Random(f"{seed}:{transaction_id}:refund-plan")

        if rng.random() >= refund_probability:
            continue

        issued: list[dict] = []

        for attempt in range(1, 3):
            remaining_minor = get_refundable_amount_minor(payment, issued)

            if remaining_minor <= 0:
                break

            partial = remaining_minor > 1 and rng.random() < partial_probability

            amount_minor = (
                rng.randint(1, remaining_minor - 1)
                if partial
                else remaining_minor
            )

            failed = rng.random() < failure_probability

            events = create_refund(
                payment,
                refund_amount_minor=amount_minor,
                previous_refund_events=issued,
                delay=sample_delay(
                    f"{transaction_id}:{attempt}", "refund", seed, timing
                ),
                processing_delay=timedelta(seconds=rng.randint(1, 120)),
                failure_reason=(
                    rng.choice(sorted(FAILURE_REASONS)) if failed else None
                ),
            )

            issued.extend(events)

            # Only a completed partial refund can be followed by another.
            if failed or not partial:
                break

            if rng.random() >= second_refund_probability:
                break

        refund_events.extend(issued)

    return refund_events
