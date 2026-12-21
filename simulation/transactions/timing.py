"""Configurable, deterministic timing for the payment lifecycle.

Real payments do not clear and settle within milliseconds: capture happens
minutes or hours after authorization, clearing is batched, and settlement
typically lands one to a few days later. Realistic gaps are what make
settlement-delay analytics, late-arriving events and out-of-order processing
meaningful downstream.

Delays are sampled deterministically from the transaction ID, the seed and
the stage, so the same inputs always produce the same timeline.
"""
import random
from dataclasses import dataclass
from datetime import timedelta

STAGES = (
    "capture",
    "clearing",
    "settlement",
    "refund",
    "reversal",
    "dispute",
    "dispute_review",
    "chargeback",
    "chargeback_resolution",
    "fraud_analysis",
    "authentication",
)

DelayRange = tuple[timedelta, timedelta]


def _validate_range(name: str, delay_range: DelayRange) -> None:
    if (
        not isinstance(delay_range, tuple)
        or len(delay_range) != 2
        or not all(isinstance(d, timedelta) for d in delay_range)
    ):
        raise ValueError(f"{name} must be a (min, max) tuple of timedeltas.")

    low, high = delay_range

    if low < timedelta(0):
        raise ValueError(f"{name} minimum cannot be negative.")

    if high < low:
        raise ValueError(f"{name} maximum cannot be less than its minimum.")


@dataclass(frozen=True)
class LifecycleTiming:
    """Delay ranges (min, max) applied before each lifecycle stage."""

    capture_delay: DelayRange = (timedelta(minutes=1), timedelta(hours=6))
    clearing_delay: DelayRange = (timedelta(hours=4), timedelta(hours=36))
    settlement_delay: DelayRange = (timedelta(days=1), timedelta(days=3))
    # Time between the last event of the original payment and a refund.
    refund_delay: DelayRange = (timedelta(days=1), timedelta(days=30))
    # Time between the authorization (or last capture) and a reversal.
    reversal_delay: DelayRange = (timedelta(minutes=1), timedelta(hours=48))
    # Time between the last event of the original payment and a dispute.
    dispute_delay: DelayRange = (timedelta(days=1), timedelta(days=60))
    # Time between a dispute opening and its review, or review and withdrawal.
    dispute_review_delay: DelayRange = (timedelta(days=1), timedelta(days=7))
    # Time between the dispute (or review) and the chargeback.
    chargeback_delay: DelayRange = (timedelta(days=2), timedelta(days=14))
    # Time between the chargeback and its outcome.
    chargeback_resolution_delay: DelayRange = (
        timedelta(days=14),
        timedelta(days=45),
    )
    # Time between the authorization decision and the fraud signal.
    fraud_analysis_delay: DelayRange = (
        timedelta(seconds=1),
        timedelta(minutes=5),
    )
    # Time the cardholder takes to answer an authentication challenge.
    authentication_delay: DelayRange = (timedelta(seconds=5), timedelta(seconds=90))

    def __post_init__(self) -> None:
        _validate_range("capture_delay", self.capture_delay)
        _validate_range("clearing_delay", self.clearing_delay)
        _validate_range("settlement_delay", self.settlement_delay)
        _validate_range("refund_delay", self.refund_delay)
        _validate_range("reversal_delay", self.reversal_delay)
        _validate_range("dispute_delay", self.dispute_delay)
        _validate_range("dispute_review_delay", self.dispute_review_delay)
        _validate_range("chargeback_delay", self.chargeback_delay)
        _validate_range(
            "chargeback_resolution_delay", self.chargeback_resolution_delay
        )
        _validate_range("fraud_analysis_delay", self.fraud_analysis_delay)
        _validate_range("authentication_delay", self.authentication_delay)

    def range_for(self, stage: str) -> DelayRange:
        if stage not in STAGES:
            raise ValueError(f"Unknown lifecycle stage: {stage}")

        return getattr(self, f"{stage}_delay")


DEFAULT_TIMING = LifecycleTiming()

NO_DELAY_TIMING = LifecycleTiming(
    capture_delay=(timedelta(0), timedelta(0)),
    clearing_delay=(timedelta(0), timedelta(0)),
    settlement_delay=(timedelta(0), timedelta(0)),
    refund_delay=(timedelta(0), timedelta(0)),
    reversal_delay=(timedelta(0), timedelta(0)),
    dispute_delay=(timedelta(0), timedelta(0)),
    dispute_review_delay=(timedelta(0), timedelta(0)),
    chargeback_delay=(timedelta(0), timedelta(0)),
    chargeback_resolution_delay=(timedelta(0), timedelta(0)),
    fraud_analysis_delay=(timedelta(0), timedelta(0)),
    authentication_delay=(timedelta(0), timedelta(0)),
)


def sample_delay(
    transaction_id: str,
    stage: str,
    seed: int = 0,
    timing: LifecycleTiming = DEFAULT_TIMING,
) -> timedelta:
    """Return a reproducible delay for one stage of one transaction."""
    if not isinstance(transaction_id, str) or not transaction_id:
        raise ValueError("transaction_id must be a non-empty string.")

    low, high = timing.range_for(stage)

    rng = random.Random(f"{seed}:{transaction_id}:{stage}")

    seconds = rng.randint(
        int(low.total_seconds()),
        int(high.total_seconds()),
    )

    return timedelta(seconds=seconds)


def sample_lifecycle_delays(
    transaction_id: str,
    seed: int = 0,
    timing: LifecycleTiming = DEFAULT_TIMING,
) -> dict[str, timedelta]:
    """Return the delay before each lifecycle stage."""
    return {
        stage: sample_delay(transaction_id, stage, seed, timing)
        for stage in STAGES
    }
