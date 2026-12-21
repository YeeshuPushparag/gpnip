"""Rule-based fraud detector.

Scores each transaction from behavioural features (see ``features.py``) using
thresholds from ``FraudConfig``. It never sees ground-truth labels, and it
scores only from a card's earlier activity.

The result is an *assessment* per transaction:

    transaction_id, risk_score (0-100), risk_level (LOW | MEDIUM | HIGH),
    rules_triggered, model_version

Assessments of MEDIUM and HIGH risk can be turned into fraud signal events
(see ``signals.py``). This is analytical scoring, not a live authorization
decision.
"""
from simulation.fraud.config import DEFAULT_CONFIG, FraudConfig
from simulation.fraud.features import compute_features

RULES = (
    "HIGH_VELOCITY",
    "MERCHANT_BURST",
    "CARD_TESTING",
    "IMPOSSIBLE_TRAVEL",
    "CROSS_BORDER_HIGH_VALUE",
    "HIGH_VALUE",
    "NIGHT_HIGH_VALUE",
)


def risk_level(score: int, config: FraudConfig = DEFAULT_CONFIG) -> str:
    """Map a risk score to LOW, MEDIUM or HIGH."""
    if score >= config.high_threshold:
        return "HIGH"

    if score >= config.medium_threshold:
        return "MEDIUM"

    return "LOW"


def triggered_rules(
    features: dict,
    config: FraudConfig = DEFAULT_CONFIG,
) -> list[tuple[str, int]]:
    """Return (rule, points) for every rule the features trigger."""
    triggered = []

    if features["txn_count_window"] >= config.velocity_count_threshold:
        triggered.append(("HIGH_VELOCITY", config.velocity_points))

    if (
        features["distinct_merchants_window"]
        >= config.merchant_burst_distinct_threshold
    ):
        triggered.append(("MERCHANT_BURST", config.merchant_burst_points))

    if features["prior_small_same_merchant"] >= config.card_testing_min_prior:
        triggered.append(("CARD_TESTING", config.card_testing_points))

    if features["other_country_in_travel_window"]:
        triggered.append(
            ("IMPOSSIBLE_TRAVEL", config.impossible_travel_points)
        )

    if (
        features["is_cross_border"]
        and features["merchant_category"] in config.high_risk_categories
        and features["amount_range_position"]
        >= config.cross_border_high_value_position
    ):
        triggered.append(
            ("CROSS_BORDER_HIGH_VALUE", config.cross_border_high_value_points)
        )

    high_value = (
        features["amount_range_position"] >= config.high_value_position
    )

    if high_value:
        triggered.append(("HIGH_VALUE", config.high_value_points))

        if features["is_night"]:
            triggered.append(
                ("NIGHT_HIGH_VALUE", config.night_high_value_points)
            )

    return triggered


def score_transactions(
    transactions: list[dict],
    config: FraudConfig = DEFAULT_CONFIG,
) -> list[dict]:
    """
    Score every transaction. Returns one assessment per input transaction, in
    input order.
    """
    if not isinstance(config, FraudConfig):
        raise ValueError("config must be a FraudConfig.")

    features = compute_features(transactions, config)

    assessments = []

    for transaction in transactions:
        transaction_id = transaction["transaction_id"]
        rules = triggered_rules(features[transaction_id], config)
        score = min(100, sum(points for _, points in rules))

        assessments.append({
            "transaction_id": transaction_id,
            "risk_score": score,
            "risk_level": risk_level(score, config),
            "rules_triggered": [name for name, _ in rules],
            "model_version": config.model_version,
        })

    return assessments
