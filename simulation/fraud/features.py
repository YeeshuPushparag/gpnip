"""Behavioural features for fraud scoring.

Features are computed per transaction from the card's *earlier* transactions
only, never later ones, so a transaction is scored with what the network knew
at that moment. Appending newer transactions never changes an older score.
"""
from collections import deque
from datetime import datetime, timedelta

from simulation.fraud.config import DEFAULT_CONFIG, FraudConfig
from simulation.transactions.generator import CATEGORY_AMOUNT_RANGES


def _position_in_category(category: str, amount_minor: int) -> float:
    """Where the amount falls in its category's usual range (0 to 1)."""
    bounds = CATEGORY_AMOUNT_RANGES.get(category)

    if bounds is None:
        return 0.0

    low, high = bounds

    return min(1.0, max(0.0, (amount_minor - low) / (high - low)))


def compute_features(
    transactions: list[dict],
    config: FraudConfig = DEFAULT_CONFIG,
) -> dict[str, dict]:
    """
    Compute features for every transaction, keyed by transaction_id.

    Transactions may arrive in any order; each is evaluated against the earlier
    transactions of its own card (ties keep input order).

    Features:
        txn_count_window
            This card's purchases in the velocity window, including this one.
        distinct_merchants_window
            Different merchants among them.
        prior_small_same_merchant
            Earlier tiny purchases at this merchant inside the card-testing
            window.
        other_country_in_travel_window
            True when the card was used in another country inside the travel
            window.
        amount_range_position
            Where the amount sits in its category's usual range (0 to 1).
        is_cross_border, is_night, is_ecommerce
            Plain flags.
    """
    if not isinstance(transactions, list):
        raise ValueError("transactions must be a list.")

    parsed = []

    for index, transaction in enumerate(transactions):
        if not isinstance(transaction, dict):
            raise ValueError("Every transaction must be an object.")

        try:
            parsed.append((
                datetime.fromisoformat(transaction["transaction_timestamp"]),
                index,
                transaction,
            ))
        except (KeyError, TypeError, ValueError):
            raise ValueError(
                "Every transaction needs an ISO transaction_timestamp."
            ) from None

    parsed.sort(key=lambda item: (item[0], item[1]))

    longest = timedelta(minutes=max(
        config.velocity_window_minutes,
        config.card_testing_window_minutes,
        config.travel_window_minutes,
    ))
    velocity = timedelta(minutes=config.velocity_window_minutes)
    testing = timedelta(minutes=config.card_testing_window_minutes)
    travel = timedelta(minutes=config.travel_window_minutes)

    history: dict[str, deque] = {}
    features: dict[str, dict] = {}

    for moment, _, transaction in parsed:
        transaction_id = transaction["transaction_id"]

        if transaction_id in features:
            raise ValueError(f"Duplicate transaction_id {transaction_id}.")

        recent = history.setdefault(transaction["card_id"], deque())

        while recent and moment - recent[0][0] > longest:
            recent.popleft()

        merchant = transaction["merchant_id"]
        country = transaction["merchant_country_code"]

        in_velocity = [e for e in recent if moment - e[0] <= velocity]

        features[transaction_id] = {
            "txn_count_window": len(in_velocity) + 1,
            "distinct_merchants_window": len(
                {e[1] for e in in_velocity} | {merchant}
            ),
            "prior_small_same_merchant": sum(
                1
                for e in recent
                if moment - e[0] <= testing
                and e[1] == merchant
                and e[3] <= config.card_testing_small_amount_minor
            ),
            "other_country_in_travel_window": any(
                moment - e[0] <= travel and e[2] != country for e in recent
            ),
            "amount_range_position": _position_in_category(
                transaction["merchant_category"], transaction["amount_minor"]
            ),
            "is_cross_border": bool(transaction["is_cross_border"]),
            "is_night": (
                config.night_start_hour <= moment.hour < config.night_end_hour
            ),
            "is_ecommerce": transaction.get("channel") == "ECOMMERCE",
            "merchant_category": transaction["merchant_category"],
        }

        recent.append((moment, merchant, country, transaction["amount_minor"]))

    return features
