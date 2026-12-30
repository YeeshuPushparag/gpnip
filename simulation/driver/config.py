"""Settings for one simulation run (one batch of transactions)."""
from dataclasses import dataclass, field
from datetime import datetime, timezone

from simulation.authentication.config import (
    DEFAULT_AUTH_CONFIG,
    AuthenticationConfig,
)
from simulation.fraud.config import DEFAULT_CONFIG, FraudConfig
from simulation.transactions.common import validate_probability
from simulation.transactions.timing import DEFAULT_TIMING, LifecycleTiming


@dataclass(frozen=True)
class RunConfig:
    transactions: int = 1000
    seed: int = 42
    # Batch number; part of every transaction id, so batches never collide.
    batch: int = 1
    # Transactions fall in the 90 days before this moment.
    as_of: datetime = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
    fraud_rate: float = 0.02
    # Approved payments that are never captured (candidates for cancellation).
    uncaptured_probability: float = 0.04
    # Approved payments captured only in part.
    partial_capture_probability: float = 0.05
    fraud: FraudConfig = field(default=DEFAULT_CONFIG)
    authentication: AuthenticationConfig = field(default=DEFAULT_AUTH_CONFIG)
    timing: LifecycleTiming = field(default=DEFAULT_TIMING)

    def __post_init__(self) -> None:
        for name in ("transactions", "seed", "batch"):
            value = getattr(self, name)

            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer.")

        if self.transactions <= 0:
            raise ValueError("transactions must be positive.")

        # 1 to 1000 are ordinary batches; the payment pools count from 1001 on.
        if not 1 <= self.batch <= 999_999:
            raise ValueError("batch must be from 1 to 999999.")

        if (
            not isinstance(self.as_of, datetime)
            or self.as_of.utcoffset() is None
        ):
            raise ValueError("as_of must be a timezone-aware datetime.")

        for name in (
            "fraud_rate", "uncaptured_probability",
            "partial_capture_probability",
        ):
            validate_probability(name, getattr(self, name))

        if self.uncaptured_probability + self.partial_capture_probability > 1:
            raise ValueError(
                "uncaptured_probability + partial_capture_probability "
                "cannot exceed 1."
            )

        if not isinstance(self.fraud, FraudConfig):
            raise ValueError("fraud must be a FraudConfig.")

        if not isinstance(self.authentication, AuthenticationConfig):
            raise ValueError("authentication must be an AuthenticationConfig.")

        if not isinstance(self.timing, LifecycleTiming):
            raise ValueError("timing must be a LifecycleTiming.")
