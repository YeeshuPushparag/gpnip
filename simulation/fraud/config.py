"""Fraud detector configuration.

Every threshold and point value lives here, so the detector can be tuned (or
tested) without touching its logic. A transaction's risk score is the sum of the
points of the rules it triggers, capped at 100. The score maps to a level:

    score <  medium_threshold                      LOW
    medium_threshold <= score < high_threshold     MEDIUM
    score >= high_threshold                        HIGH
"""
from dataclasses import dataclass, fields

MODEL_VERSION = "rules-v1"

RISK_LEVELS = ("LOW", "MEDIUM", "HIGH")

# Levels that raise a fraud signal.
SIGNAL_LEVELS = frozenset({"MEDIUM", "HIGH"})


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@dataclass(frozen=True)
class FraudConfig:
    """Thresholds and point values for the rule-based detector."""

    # Many purchases on one card in a short time.
    velocity_window_minutes: int = 60
    velocity_count_threshold: int = 5
    velocity_points: int = 30

    # Many different merchants in the same window.
    merchant_burst_distinct_threshold: int = 4
    merchant_burst_points: int = 15

    # Several tiny purchases at one merchant just before this one.
    card_testing_window_minutes: int = 15
    card_testing_small_amount_minor: int = 500
    card_testing_min_prior: int = 3
    card_testing_points: int = 45

    # The card was used in a different country a short time ago.
    travel_window_minutes: int = 120
    impossible_travel_points: int = 35

    # A large foreign purchase in a high-risk category.
    cross_border_high_value_position: float = 0.7
    cross_border_high_value_points: int = 40
    high_risk_categories: tuple = (
        "ELECTRONICS",
        "AIRLINES",
        "DEPARTMENT_STORE",
    )

    # An amount near the top of what the category normally sees.
    high_value_position: float = 0.9
    high_value_points: int = 20

    # A high-value purchase in the small hours (UTC), on top of the above.
    night_start_hour: int = 1
    night_end_hour: int = 5
    night_high_value_points: int = 25

    medium_threshold: int = 40
    high_threshold: int = 70

    model_version: str = MODEL_VERSION

    def __post_init__(self) -> None:
        positive_ints = (
            "velocity_window_minutes",
            "velocity_count_threshold",
            "merchant_burst_distinct_threshold",
            "card_testing_window_minutes",
            "card_testing_small_amount_minor",
            "card_testing_min_prior",
            "travel_window_minutes",
        )
        point_fields = (
            "velocity_points",
            "merchant_burst_points",
            "card_testing_points",
            "impossible_travel_points",
            "cross_border_high_value_points",
            "high_value_points",
            "night_high_value_points",
        )

        for name in positive_ints:
            if not _is_int(getattr(self, name)) or getattr(self, name) <= 0:
                raise ValueError(f"{name} must be a positive integer.")

        for name in point_fields:
            value = getattr(self, name)

            if not _is_int(value) or not 0 <= value <= 100:
                raise ValueError(f"{name} must be an integer from 0 to 100.")

        for name in ("cross_border_high_value_position", "high_value_position"):
            value = getattr(self, name)

            if not _is_number(value) or not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be between 0 and 1.")

        for name in ("night_start_hour", "night_end_hour"):
            value = getattr(self, name)

            if not _is_int(value) or not 0 <= value <= 24:
                raise ValueError(f"{name} must be an integer from 0 to 24.")

        if self.night_start_hour >= self.night_end_hour:
            raise ValueError(
                "night_start_hour must be earlier than night_end_hour."
            )

        if (
            not _is_int(self.medium_threshold)
            or not _is_int(self.high_threshold)
            or not 0 < self.medium_threshold < self.high_threshold <= 100
        ):
            raise ValueError(
                "Thresholds must satisfy 0 < medium_threshold < "
                "high_threshold <= 100."
            )

        if (
            not isinstance(self.high_risk_categories, tuple)
            or not all(isinstance(c, str) for c in self.high_risk_categories)
        ):
            raise ValueError("high_risk_categories must be a tuple of strings.")

        if not isinstance(self.model_version, str) or not self.model_version:
            raise ValueError("model_version must be a non-empty string.")

    def to_dict(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self)}


DEFAULT_CONFIG = FraudConfig()
