import inspect
import random
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from simulation.fraud.config import (
    DEFAULT_CONFIG,
    MODEL_VERSION,
    RISK_LEVELS,
    SIGNAL_LEVELS,
    FraudConfig,
)
from simulation.fraud.detector import (
    RULES,
    risk_level,
    score_transactions,
    triggered_rules,
)
from simulation.fraud.features import compute_features

BASE = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)

_counter = 0


def txn(
    transaction_id,
    minutes=0,
    card="card-1",
    merchant="merch-1",
    country="US",
    issuing="US",
    amount=1000,
    category="GROCERY",
    channel="POS",
    at=None,
):
    moment = at if at is not None else BASE + timedelta(minutes=minutes)

    return {
        "transaction_id": transaction_id,
        "card_id": card,
        "merchant_id": merchant,
        "merchant_country_code": country,
        "card_issuing_country_code": issuing,
        "is_cross_border": country != issuing,
        "amount_minor": amount,
        "merchant_category": category,
        "channel": channel,
        "transaction_timestamp": moment.isoformat(),
    }


def quiet(**overrides):
    """Features that trigger no rule."""
    features = {
        "txn_count_window": 1,
        "distinct_merchants_window": 1,
        "prior_small_same_merchant": 0,
        "other_country_in_travel_window": False,
        "amount_range_position": 0.1,
        "is_cross_border": False,
        "is_night": False,
        "is_ecommerce": False,
        "merchant_category": "GROCERY",
    }
    features.update(overrides)
    return features


def rule_names(**overrides):
    return [name for name, _ in triggered_rules(quiet(**overrides))]


# ----------------------------------- config --------------------------------

def test_default_config_is_valid_and_exposes_its_values():
    assert DEFAULT_CONFIG.model_version == MODEL_VERSION
    assert DEFAULT_CONFIG.to_dict()["medium_threshold"] == 40
    assert SIGNAL_LEVELS == {"MEDIUM", "HIGH"}
    assert RISK_LEVELS == ("LOW", "MEDIUM", "HIGH")


@pytest.mark.parametrize(
    "overrides",
    [
        {"velocity_window_minutes": 0},
        {"velocity_count_threshold": -1},
        {"card_testing_min_prior": 1.5},
        {"travel_window_minutes": True},
        {"velocity_points": 101},
        {"high_value_points": -1},
        {"night_high_value_points": "5"},
        {"high_value_position": 1.1},
        {"cross_border_high_value_position": -0.1},
        {"night_start_hour": 5, "night_end_hour": 5},
        {"night_end_hour": 25},
        {"medium_threshold": 0},
        {"medium_threshold": 70, "high_threshold": 70},
        {"high_threshold": 101},
        {"high_risk_categories": ["ELECTRONICS"]},
        {"high_risk_categories": (1,)},
        {"model_version": ""},
    ],
)
def test_invalid_config_is_rejected(overrides):
    with pytest.raises(ValueError):
        FraudConfig(**overrides)


def test_config_is_immutable():
    with pytest.raises(Exception):
        DEFAULT_CONFIG.velocity_points = 1


# --------------------------------- features --------------------------------

def feats(transactions, **kwargs):
    return compute_features(transactions, **kwargs)


def test_velocity_counts_the_cards_recent_purchases_including_this_one():
    transactions = [txn(f"t{i}", minutes=i * 5) for i in range(1, 6)]

    result = feats(transactions)

    assert [result[f"t{i}"]["txn_count_window"] for i in range(1, 6)] == [
        1, 2, 3, 4, 5
    ]


def test_velocity_ignores_purchases_outside_the_window_and_other_cards():
    transactions = [
        txn("old", minutes=0),
        txn("other-card", minutes=50, card="card-2"),
        txn("now", minutes=90),
    ]

    assert feats(transactions)["now"]["txn_count_window"] == 1


def test_distinct_merchants_in_the_window():
    transactions = [
        txn("a", 0, merchant="m1"),
        txn("b", 5, merchant="m2"),
        txn("c", 10, merchant="m1"),
        txn("d", 15, merchant="m3"),
    ]

    result = feats(transactions)

    assert result["c"]["distinct_merchants_window"] == 2
    assert result["d"]["distinct_merchants_window"] == 3


def test_prior_small_purchases_at_the_same_merchant():
    transactions = [
        txn("a", 0, amount=200, merchant="m1"),
        txn("b", 1, amount=300, merchant="m1"),
        txn("c", 2, amount=400, merchant="m1"),
        txn("d", 3, amount=90000, merchant="m1"),
        txn("e", 4, amount=300, merchant="m2"),
    ]

    result = feats(transactions)

    assert result["d"]["prior_small_same_merchant"] == 3
    assert result["e"]["prior_small_same_merchant"] == 0
    assert result["a"]["prior_small_same_merchant"] == 0


def test_small_purchases_outside_the_window_or_too_large_do_not_count():
    transactions = [
        txn("old", 0, amount=200),
        txn("big", 1, amount=501),
        txn("now", 30),
    ]

    assert feats(transactions)["now"]["prior_small_same_merchant"] == 0


def test_other_country_within_the_travel_window():
    transactions = [
        txn("home", 0, country="US", merchant="m1"),
        txn("abroad", 60, country="DE", issuing="US", merchant="m2"),
        txn("later", 400, country="DE", issuing="US", merchant="m3"),
        txn("same-country", 410, country="DE", issuing="US", merchant="m4"),
    ]

    result = feats(transactions)

    assert result["home"]["other_country_in_travel_window"] is False
    assert result["abroad"]["other_country_in_travel_window"] is True
    assert result["later"]["other_country_in_travel_window"] is False
    assert result["same-country"]["other_country_in_travel_window"] is False


def test_amount_position_in_the_category_range():
    transactions = [
        txn("low", 0, amount=100, category="GROCERY"),
        txn("high", 1, amount=150000, category="GROCERY"),
        txn("over", 2, amount=999999, category="GROCERY"),
        txn("below", 3, amount=1, category="GROCERY"),
        txn("unknown", 4, amount=5000, category="MYSTERY"),
    ]

    result = feats(transactions)

    assert result["low"]["amount_range_position"] == 0.0
    assert result["high"]["amount_range_position"] == 1.0
    assert result["over"]["amount_range_position"] == 1.0
    assert result["below"]["amount_range_position"] == 0.0
    assert result["unknown"]["amount_range_position"] == 0.0


@pytest.mark.parametrize(
    "hour,minute,expected",
    [(0, 59, False), (1, 0, True), (4, 59, True), (5, 0, False), (12, 0, False)],
)
def test_night_window(hour, minute, expected):
    moment = datetime(2026, 12, 1, hour, minute, tzinfo=timezone.utc)

    assert feats([txn("t", at=moment)])["t"]["is_night"] is expected


def test_flags_are_copied_from_the_transaction():
    result = feats([
        txn("t", country="DE", issuing="US", channel="ECOMMERCE",
            category="AIRLINES")
    ])["t"]

    assert result["is_cross_border"] is True
    assert result["is_ecommerce"] is True
    assert result["merchant_category"] == "AIRLINES"


def test_input_order_does_not_matter():
    transactions = [
        txn(f"t{i}", minutes=i * 3, merchant=f"m{i % 3}", amount=300)
        for i in range(12)
    ]
    shuffled = transactions[:]
    random.Random(1).shuffle(shuffled)

    assert feats(shuffled) == feats(transactions)


def test_a_transaction_is_scored_without_looking_at_later_ones():
    transactions = [txn(f"t{i}", minutes=i, amount=300) for i in range(8)]

    early = feats(transactions[:4])
    later = feats(transactions)

    for transaction_id, values in early.items():
        assert later[transaction_id] == values


def test_equal_timestamps_keep_input_order():
    transactions = [txn("first", 0), txn("second", 0)]

    result = feats(transactions)

    assert result["first"]["txn_count_window"] == 1
    assert result["second"]["txn_count_window"] == 2


def test_invalid_transactions_are_rejected():
    with pytest.raises(ValueError, match="must be a list"):
        feats("nope")

    with pytest.raises(ValueError, match="must be an object"):
        feats(["nope"])

    with pytest.raises(ValueError, match="ISO transaction_timestamp"):
        feats([{**txn("t"), "transaction_timestamp": "yesterday"}])

    with pytest.raises(ValueError, match="ISO transaction_timestamp"):
        broken = txn("t")
        del broken["transaction_timestamp"]
        feats([broken])

    with pytest.raises(ValueError, match="Duplicate transaction_id"):
        feats([txn("t", 0), txn("t", 1)])


def test_custom_windows_change_the_features():
    narrow = replace(DEFAULT_CONFIG, velocity_window_minutes=5)
    transactions = [txn("a", 0), txn("b", 10)]

    assert feats(transactions)["b"]["txn_count_window"] == 2
    assert feats(transactions, config=narrow)["b"]["txn_count_window"] == 1


# ----------------------------------- rules ---------------------------------

def test_quiet_features_trigger_nothing():
    assert rule_names() == []


def test_each_rule_fires_on_its_own_threshold():
    assert rule_names(txn_count_window=4) == []
    assert rule_names(txn_count_window=5) == ["HIGH_VELOCITY"]

    assert rule_names(distinct_merchants_window=3) == []
    assert rule_names(distinct_merchants_window=4) == ["MERCHANT_BURST"]

    assert rule_names(prior_small_same_merchant=2) == []
    assert rule_names(prior_small_same_merchant=3) == ["CARD_TESTING"]

    assert rule_names(other_country_in_travel_window=True) == [
        "IMPOSSIBLE_TRAVEL"
    ]

    assert rule_names(amount_range_position=0.89) == []
    assert rule_names(amount_range_position=0.9) == ["HIGH_VALUE"]


def test_cross_border_rule_needs_all_three_conditions():
    assert rule_names(
        is_cross_border=True, merchant_category="ELECTRONICS",
        amount_range_position=0.7,
    ) == ["CROSS_BORDER_HIGH_VALUE"]

    assert rule_names(
        is_cross_border=False, merchant_category="ELECTRONICS",
        amount_range_position=0.7,
    ) == []
    assert rule_names(
        is_cross_border=True, merchant_category="GROCERY",
        amount_range_position=0.7,
    ) == []
    assert rule_names(
        is_cross_border=True, merchant_category="ELECTRONICS",
        amount_range_position=0.69,
    ) == []


def test_night_rule_only_adds_to_high_value():
    assert rule_names(is_night=True) == []
    assert rule_names(is_night=True, amount_range_position=0.95) == [
        "HIGH_VALUE", "NIGHT_HIGH_VALUE"
    ]


def test_every_rule_name_is_known():
    triggered = triggered_rules(quiet(
        txn_count_window=9, distinct_merchants_window=9,
        prior_small_same_merchant=9, other_country_in_travel_window=True,
        amount_range_position=1.0, is_cross_border=True, is_night=True,
        merchant_category="AIRLINES",
    ))

    assert {name for name, _ in triggered} == set(RULES)


def test_points_come_from_the_config():
    config = replace(DEFAULT_CONFIG, velocity_points=7)

    assert triggered_rules(quiet(txn_count_window=5), config) == [
        ("HIGH_VELOCITY", 7)
    ]


# ---------------------------------- scoring --------------------------------

@pytest.mark.parametrize(
    "score,level",
    [(0, "LOW"), (39, "LOW"), (40, "MEDIUM"), (69, "MEDIUM"),
     (70, "HIGH"), (100, "HIGH")],
)
def test_risk_levels(score, level):
    assert risk_level(score) == level


def test_levels_follow_custom_thresholds():
    config = replace(DEFAULT_CONFIG, medium_threshold=10, high_threshold=20)

    assert [risk_level(s, config) for s in (9, 10, 19, 20)] == [
        "LOW", "MEDIUM", "MEDIUM", "HIGH"
    ]


def test_scores_are_the_sum_of_points_and_capped_at_100():
    heavy = replace(
        DEFAULT_CONFIG, velocity_points=90, merchant_burst_points=90
    )
    transactions = [
        txn(f"t{i}", i, merchant=f"m{i}", amount=100) for i in range(5)
    ]

    assessment = score_transactions(transactions, heavy)[-1]

    assert assessment["rules_triggered"] == ["HIGH_VELOCITY", "MERCHANT_BURST"]
    assert assessment["risk_score"] == 100
    assert assessment["risk_level"] == "HIGH"


def test_card_testing_burst_is_flagged_from_the_fourth_purchase():
    transactions = [
        txn(f"t{i}", i, merchant="shop", amount=250, country="DE",
            issuing="US", channel="ECOMMERCE")
        for i in range(1, 8)
    ]

    levels = [a["risk_level"] for a in score_transactions(transactions)]

    assert levels[:3] == ["LOW", "LOW", "LOW"]
    assert all(level != "LOW" for level in levels[3:])
    assert "CARD_TESTING" in score_transactions(transactions)[3]["rules_triggered"]


def test_assessments_have_the_documented_shape_and_input_order():
    transactions = [txn("b", 5), txn("a", 0)]

    assessments = score_transactions(transactions)

    assert [a["transaction_id"] for a in assessments] == ["b", "a"]

    for assessment in assessments:
        assert set(assessment) == {
            "transaction_id", "risk_score", "risk_level",
            "rules_triggered", "model_version",
        }
        assert assessment["model_version"] == MODEL_VERSION


def test_scoring_is_deterministic():
    transactions = [
        txn(f"t{i}", i, merchant=f"m{i % 4}", amount=1000 * i)
        for i in range(30)
    ]

    assert score_transactions(transactions) == score_transactions(transactions)


def test_the_detector_cannot_receive_labels():
    assert list(inspect.signature(score_transactions).parameters) == [
        "transactions", "config"
    ]
    assert list(inspect.signature(compute_features).parameters) == [
        "transactions", "config"
    ]


def test_labels_in_the_input_are_ignored():
    plain = [txn("a", 0), txn("b", 1)]
    marked = [{**t, "is_fraud": True, "fraud_scenario": "X"} for t in plain]

    assert score_transactions(marked) == score_transactions(plain)


def test_config_must_be_a_fraud_config():
    with pytest.raises(ValueError, match="must be a FraudConfig"):
        score_transactions([txn("a")], {"medium_threshold": 1})
