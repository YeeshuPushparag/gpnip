"""Risk-based authentication configuration.

Authentication is a decision of its own, separate from fraud scoring and from
authorization. It takes the fraud engine's risk score as an input and decides
how much friction the cardholder meets:

    score <  challenge_threshold                      FRICTIONLESS
    challenge_threshold <= score < decline_threshold  CHALLENGE (OTP)
    score >= decline_threshold                        DECLINE

Two things soften that. Exemptions skip the challenge for transactions that do
not need one (card-present purchases, low-value purchases); a high-risk
transaction is never exempt. A small sample of low-risk e-commerce purchases is
challenged anyway, as issuers do, so the challenge path keeps being exercised.

No real one-time code, password, PIN or CVV is ever generated or stored: a
challenge is only its method and its outcome.
"""
from dataclasses import dataclass, fields
from datetime import timedelta

CHALLENGE_METHODS = ("SMS_OTP", "APP_PUSH", "BIOMETRIC")

ACTIONS = ("FRICTIONLESS", "CHALLENGE", "DECLINE")

CHALLENGE_OUTCOMES = ("SUCCEEDED", "FAILED", "EXPIRED")

# Channels where the card is physically present (see terminal types).
CARD_PRESENT_CHANNELS = frozenset({"POS"})


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@dataclass(frozen=True)
class AuthenticationConfig:
    """Thresholds, exemptions and challenge behaviour."""

    challenge_threshold: int = 40
    decline_threshold: int = 70

    # Card-present purchases are verified at the terminal instead.
    exempt_card_present: bool = True

    # Purchases up to this amount (major units, e.g. 30 = 30.00) skip the
    # challenge. 0 turns the exemption off. Currencies are not converted.
    low_value_exemption_major: int = 30

    # Share of LOW-risk, non-exempt purchases challenged anyway.
    low_risk_challenge_rate: float = 0.01

    # Outcome of a challenge: the remainder of success + failure is EXPIRED.
    success_probability: float = 0.90
    failure_probability: float = 0.06

    # (method, weight) pairs.
    method_weights: tuple = (
        ("SMS_OTP", 60),
        ("APP_PUSH", 30),
        ("BIOMETRIC", 10),
    )

    # How long an unanswered challenge stays open before it expires.
    challenge_timeout: timedelta = timedelta(minutes=5)

    def __post_init__(self) -> None:
        if (
            not _is_int(self.challenge_threshold)
            or not _is_int(self.decline_threshold)
            or not 0 < self.challenge_threshold < self.decline_threshold <= 100
        ):
            raise ValueError(
                "Thresholds must satisfy 0 < challenge_threshold < "
                "decline_threshold <= 100."
            )

        if not isinstance(self.exempt_card_present, bool):
            raise ValueError("exempt_card_present must be a boolean.")

        if (
            not _is_int(self.low_value_exemption_major)
            or self.low_value_exemption_major < 0
        ):
            raise ValueError(
                "low_value_exemption_major must be a non-negative integer."
            )

        for name in (
            "low_risk_challenge_rate",
            "success_probability",
            "failure_probability",
        ):
            value = getattr(self, name)

            if not _is_number(value) or not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be between 0 and 1.")

        if self.success_probability + self.failure_probability > 1.0:
            raise ValueError(
                "success_probability + failure_probability cannot exceed 1."
            )

        weights = self.method_weights

        if (
            not isinstance(weights, tuple)
            or not weights
            or not all(
                isinstance(pair, tuple)
                and len(pair) == 2
                and pair[0] in CHALLENGE_METHODS
                and _is_number(pair[1])
                and pair[1] >= 0
                for pair in weights
            )
            or len({method for method, _ in weights}) != len(weights)
            or sum(weight for _, weight in weights) <= 0
        ):
            raise ValueError(
                "method_weights must be unique (method, weight) pairs of "
                f"{list(CHALLENGE_METHODS)} with a positive total."
            )

        if (
            not isinstance(self.challenge_timeout, timedelta)
            or self.challenge_timeout <= timedelta(0)
        ):
            raise ValueError("challenge_timeout must be a positive timedelta.")

    def to_dict(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self)}


DEFAULT_AUTH_CONFIG = AuthenticationConfig()
