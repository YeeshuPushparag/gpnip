from datetime import datetime, timezone

import pytest

from simulation.cards.generator import generate_cards
from simulation.customers.generator import generate_customers
from simulation.fraud.detector import score_transactions
from simulation.fraud.evaluation import evaluate_detector
from simulation.fraud.scenarios import (
    FRAUD_SCENARIOS,
    inject_fraud,
)
from simulation.merchants.generator import generate_merchants
from simulation.merchants.terminals import generate_merchant_terminals
from simulation.transactions.generator import generate_transactions

AS_OF = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)


def assessment(transaction_id, level):
    return {"transaction_id": transaction_id, "risk_level": level}


def label(transaction_id, scenario=None, case=None):
    return {
        "transaction_id": transaction_id,
        "is_fraud": scenario is not None,
        "fraud_scenario": scenario,
        "fraud_case_id": case,
    }


@pytest.fixture
def small():
    """
    t1 fraud HIGH      t2 fraud MEDIUM    t3 fraud LOW   (case A, scenario X)
    t4 fraud LOW       (case B, scenario Y, never flagged)
    t5 legit HIGH      t6 legit MEDIUM    t7 legit LOW   t8 legit LOW
    """
    assessments = [
        assessment("t1", "HIGH"), assessment("t2", "MEDIUM"),
        assessment("t3", "LOW"), assessment("t4", "LOW"),
        assessment("t5", "HIGH"), assessment("t6", "MEDIUM"),
        assessment("t7", "LOW"), assessment("t8", "LOW"),
    ]
    labels = [
        label("t1", "X", "A"), label("t2", "X", "A"), label("t3", "X", "A"),
        label("t4", "Y", "B"),
        label("t5"), label("t6"), label("t7"), label("t8"),
    ]
    return assessments, labels


def test_confusion_counts_and_rates_at_medium(small):
    result = evaluate_detector(*small)

    assert result["flagged"] == 4
    assert result["fraud"] == 4
    assert result["true_positives"] == 2
    assert result["false_positives"] == 2
    assert result["false_negatives"] == 2
    assert result["true_negatives"] == 2
    assert result["precision"] == 0.5
    assert result["recall"] == 0.5
    assert result["f1"] == 0.5
    assert result["false_positive_rate"] == 0.5


def test_min_level_high_is_stricter(small):
    result = evaluate_detector(*small, min_level="HIGH")

    assert result["true_positives"] == 1
    assert result["false_positives"] == 1
    assert result["precision"] == 0.5
    assert result["recall"] == 0.25


def test_min_level_low_flags_everything(small):
    result = evaluate_detector(*small, min_level="LOW")

    assert result["recall"] == 1.0
    assert result["false_positive_rate"] == 1.0


def test_scenarios_and_cases(small):
    result = evaluate_detector(*small)

    assert result["by_scenario"] == {
        "X": {"transactions": 3, "flagged": 2, "recall": 0.6667},
        "Y": {"transactions": 1, "flagged": 0, "recall": 0.0},
    }
    assert result["cases"] == {
        "cases": 2, "detected": 1, "case_recall": 0.5
    }


def test_a_case_counts_as_detected_if_any_transaction_is_flagged(small):
    assessments, labels = small

    result = evaluate_detector(assessments, labels, min_level="HIGH")

    assert result["cases"]["detected"] == 1


def test_undefined_rates_are_none():
    assessments = [assessment("a", "LOW"), assessment("b", "LOW")]
    labels = [label("a"), label("b")]

    result = evaluate_detector(assessments, labels)

    assert result["precision"] is None
    assert result["recall"] is None
    assert result["f1"] is None
    assert result["cases"] == {
        "cases": 0, "detected": 0, "case_recall": None
    }


def test_zero_f1_when_nothing_correct():
    assessments = [assessment("a", "HIGH"), assessment("b", "LOW")]
    labels = [label("a"), label("b", "X", "C")]

    result = evaluate_detector(assessments, labels)

    assert result["precision"] == 0.0
    assert result["recall"] == 0.0
    assert result["f1"] is None


def test_order_does_not_matter(small):
    assessments, labels = small

    assert evaluate_detector(assessments[::-1], labels) == (
        evaluate_detector(assessments, labels)
    )


def test_invalid_inputs_are_rejected(small):
    assessments, labels = small

    with pytest.raises(ValueError, match="min_level"):
        evaluate_detector(assessments, labels, min_level="CRITICAL")

    with pytest.raises(ValueError, match="must be lists"):
        evaluate_detector("nope", labels)

    with pytest.raises(ValueError, match="same transactions"):
        evaluate_detector(assessments[:-1], labels)

    with pytest.raises(ValueError, match="Duplicate"):
        evaluate_detector(assessments + [assessments[0]], labels)

    with pytest.raises(ValueError, match="Duplicate"):
        evaluate_detector(assessments, labels + [labels[0]])


# ----------------------- the detector on injected fraud --------------------

@pytest.fixture(scope="module")
def graded():
    customers = generate_customers(300, seed=1, as_of=AS_OF)
    cards = generate_cards(450, customers, seed=2, as_of=AS_OF)
    merchants = generate_merchants(100, seed=3)
    terminals = generate_merchant_terminals(merchants, seed=4)
    transactions = generate_transactions(
        3000, customers, cards, merchants, terminals, seed=5, as_of=AS_OF
    )
    transactions, labels = inject_fraud(
        transactions, cards, merchants, terminals, seed=3, fraud_rate=0.03
    )

    return score_transactions(transactions), labels


def test_detector_finds_every_fraud_case(graded):
    result = evaluate_detector(*graded)

    assert result["cases"]["cases"] >= 20
    assert result["cases"]["case_recall"] >= 0.9


def test_detector_has_useful_transaction_level_quality(graded):
    result = evaluate_detector(*graded)

    assert result["recall"] >= 0.6
    assert result["precision"] >= 0.4
    assert result["false_positive_rate"] <= 0.05


def test_high_risk_alerts_are_almost_always_fraud(graded):
    result = evaluate_detector(*graded, min_level="HIGH")

    assert result["precision"] >= 0.9
    assert result["recall"] < evaluate_detector(*graded)["recall"]


def test_every_scenario_is_detected_to_some_degree(graded):
    result = evaluate_detector(*graded)

    assert set(result["by_scenario"]) == set(FRAUD_SCENARIOS)
    assert all(
        bucket["recall"] >= 0.4 for bucket in result["by_scenario"].values()
    )


def test_a_blind_detector_would_score_far_worse(graded):
    assessments, labels = graded

    blind = [{**a, "risk_level": "LOW"} for a in assessments]

    assert evaluate_detector(blind, labels)["recall"] == 0.0
    assert evaluate_detector(assessments, labels)["recall"] > 0.5
