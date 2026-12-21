import json
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.cards.generator import generate_cards
from simulation.customers.generator import generate_customers
from simulation.fraud.config import DEFAULT_CONFIG
from simulation.fraud.detector import score_transactions
from simulation.fraud.scenarios import inject_fraud
from simulation.fraud.signals import (
    create_fraud_signal,
    generate_fraud_signals,
    reconcile_fraud_signals,
)
from simulation.merchants.generator import generate_merchants
from simulation.merchants.terminals import generate_merchant_terminals
from simulation.transactions.event_types import (
    ALLOWED_EVENT_TYPES,
    FRAUD_SIGNAL_TYPES,
    LINKED_TRANSACTION_TYPES,
)
from simulation.transactions.generator import generate_transactions
from simulation.transactions.lifecycle import validate_transaction_lifecycle
from simulation.transactions.reconciliation import reconcile_payment_lifecycle
from simulation.transactions.timing import (
    NO_DELAY_TIMING,
    STAGES,
    LifecycleTiming,
    sample_delay,
)

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "schemas" / "events" / "payment-event.schema.json"
)
AS_OF = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def validator():
    return Draft202012Validator(
        json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    )


@pytest.fixture
def transaction():
    return {
        "transaction_id": "txn-signal-001",
        "issuer_id": "iss-001",
        "amount_minor": 12550,
        "currency_code": "USD",
        "currency_exponent": 2,
        "is_cross_border": False,
        "transaction_status": "PENDING_AUTHORIZATION",
        "transaction_timestamp": "2026-12-19T10:00:00+00:00",
    }


@pytest.fixture
def authorization(transaction):
    return authorize_transaction(transaction)


@pytest.fixture
def assessment():
    return {
        "transaction_id": "txn-signal-001",
        "risk_score": 55,
        "risk_level": "MEDIUM",
        "rules_triggered": ["HIGH_VALUE", "NIGHT_HIGH_VALUE"],
        "model_version": "rules-v1",
    }


def errors(validator, event):
    return list(validator.iter_errors(event))


# ---------------------------------- event ---------------------------------

def test_signal_is_its_own_transaction_with_shared_correlation(
    assessment, authorization
):
    (event,) = create_fraud_signal(assessment, authorization)

    assert event["event_type"] == "FRAUD_SIGNAL_RAISED"
    assert event["transaction_id"] == "fraud-signal-txn-signal-001"
    assert event["correlation_id"] == authorization["correlation_id"]
    assert event["event_sequence"] == 1
    assert event["schema_version"] == "1.1"
    assert event["source_system"] == "fraud_engine"

    assert event["payload"] == {
        "signal_id": "sig-txn-signal-001",
        "original_transaction_id": "txn-signal-001",
        "risk_score": 55,
        "risk_level": "MEDIUM",
        "rules_triggered": ["HIGH_VALUE", "NIGHT_HIGH_VALUE"],
        "model_version": "rules-v1",
    }


def test_signal_follows_the_authorization_decision(assessment, authorization):
    (event,) = create_fraud_signal(
        assessment, authorization, delay=timedelta(seconds=90)
    )

    gap = (
        datetime.fromisoformat(event["event_timestamp"])
        - datetime.fromisoformat(authorization["event_timestamp"])
    )

    assert gap >= timedelta(seconds=90)


def test_signal_is_reproducible(assessment, authorization):
    assert create_fraud_signal(assessment, authorization) == (
        create_fraud_signal(assessment, authorization)
    )


def test_signal_carries_no_ground_truth(assessment, authorization):
    (event,) = create_fraud_signal(assessment, authorization)

    text = json.dumps(event).lower()

    for word in ("is_fraud", "fraud_scenario", "fraud_case", "label"):
        assert word not in text


def test_signal_can_follow_a_declined_authorization(assessment, transaction):
    transaction["amount_minor"] = 6_000_000
    declined = authorize_transaction(transaction)

    (event,) = create_fraud_signal(assessment, declined)

    assert event["payload"]["original_transaction_id"] == "txn-signal-001"


def test_low_risk_assessments_raise_no_signal(assessment, authorization):
    assessment["risk_level"] = "LOW"

    with pytest.raises(ValueError, match="Only MEDIUM and HIGH"):
        create_fraud_signal(assessment, authorization)


@pytest.mark.parametrize(
    "changes,message",
    [
        ({"risk_score": 101}, "risk_score"),
        ({"risk_score": -1}, "risk_score"),
        ({"risk_score": 55.5}, "risk_score"),
        ({"risk_score": True}, "risk_score"),
        ({"rules_triggered": []}, "rules_triggered"),
        ({"rules_triggered": ["A", "A"]}, "rules_triggered"),
        ({"rules_triggered": "HIGH_VALUE"}, "rules_triggered"),
        ({"model_version": ""}, "model_version"),
        ({"transaction_id": ""}, "transaction_id"),
    ],
)
def test_invalid_assessments_are_rejected(
    assessment, authorization, changes, message
):
    assessment.update(changes)

    with pytest.raises(ValueError, match=message):
        create_fraud_signal(assessment, authorization)


def test_invalid_inputs_are_rejected(assessment, authorization, transaction):
    with pytest.raises(ValueError, match="must be an object"):
        create_fraud_signal("nope", authorization)

    with pytest.raises(ValueError, match="authorization decision"):
        create_fraud_signal(assessment, {"event_type": "CAPTURE_COMPLETED"})

    other = deepcopy(authorization)
    other["transaction_id"] = "txn-other"

    with pytest.raises(ValueError, match="different transactions"):
        create_fraud_signal(assessment, other)

    with pytest.raises(ValueError, match="cannot be negative"):
        create_fraud_signal(assessment, authorization, delay=timedelta(-1))


# --------------------------- schema and lifecycle -------------------------

def test_signal_matches_the_schema(assessment, authorization, validator):
    (event,) = create_fraud_signal(assessment, authorization)

    assert not errors(validator, event)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda e: e["payload"].update(risk_level="LOW"),
        lambda e: e["payload"].update(risk_level="CRITICAL"),
        lambda e: e["payload"].update(risk_score=101),
        lambda e: e["payload"].update(risk_score=-1),
        lambda e: e["payload"].update(risk_score=55.5),
        lambda e: e["payload"].update(rules_triggered=["a_b"]),
        lambda e: e["payload"].update(rules_triggered=["A", "A"]),
        lambda e: e["payload"].update(rules_triggered="A"),
        lambda e: e["payload"].update(is_fraud=True),
        lambda e: e["payload"].pop("model_version"),
        lambda e: e["payload"].pop("signal_id"),
        lambda e: e.update(schema_version="1.0"),
    ],
)
def test_invalid_signal_events_fail_the_schema(
    assessment, authorization, validator, mutate
):
    (event,) = create_fraud_signal(assessment, authorization)
    mutate(event)

    assert errors(validator, event)


def test_signal_event_type_is_registered():
    assert FRAUD_SIGNAL_TYPES == {"FRAUD_SIGNAL_RAISED"}
    assert FRAUD_SIGNAL_TYPES <= LINKED_TRANSACTION_TYPES
    assert FRAUD_SIGNAL_TYPES <= ALLOWED_EVENT_TYPES


def test_signal_lifecycle_validates(assessment, authorization):
    events = create_fraud_signal(assessment, authorization)

    validate_transaction_lifecycle(events)


def test_signal_lifecycle_rejects_bad_shapes(assessment, authorization):
    (event,) = create_fraud_signal(assessment, authorization)

    twice = [event, {**deepcopy(event), "event_sequence": 2}]
    with pytest.raises(ValueError, match="unexpected event order"):
        validate_transaction_lifecycle(twice)

    wrong_start = deepcopy(event)
    wrong_start["event_sequence"] = 2
    with pytest.raises(ValueError, match="contiguous"):
        validate_transaction_lifecycle([wrong_start])

    selfish = deepcopy(event)
    selfish["payload"]["original_transaction_id"] = selfish["transaction_id"]
    with pytest.raises(ValueError, match="cannot reference itself"):
        validate_transaction_lifecycle([selfish])


def test_payment_lifecycle_rejects_signal_events(
    assessment, transaction, authorization
):
    capture = capture_transaction(transaction, authorization)
    (event,) = create_fraud_signal(assessment, authorization)
    event["transaction_id"] = authorization["transaction_id"]
    event["event_sequence"] = 10

    with pytest.raises(ValueError, match="cannot be part of a payment"):
        validate_transaction_lifecycle([authorization, capture, event])

    with pytest.raises(ValueError):
        reconcile_payment_lifecycle([authorization, capture, event])


# ------------------------------ reconciliation ----------------------------

def test_reconcile_reports_the_signal(assessment, authorization):
    events = create_fraud_signal(assessment, authorization)

    assert reconcile_fraud_signals([authorization], events) == {
        "original_transaction_id": "txn-signal-001",
        "correlation_id": authorization["correlation_id"],
        "signal_count": 1,
        "risk_score": 55,
        "risk_level": "MEDIUM",
        "rules_triggered": ["HIGH_VALUE", "NIGHT_HIGH_VALUE"],
        "reconciled": True,
    }


def test_reconcile_works_with_a_whole_payment(
    assessment, transaction, authorization
):
    capture = capture_transaction(transaction, authorization)

    assert reconcile_fraud_signals(
        [authorization, capture],
        create_fraud_signal(assessment, authorization),
    )["reconciled"]


def test_reconcile_checks_the_level_against_the_configured_thresholds(
    assessment, authorization
):
    events = create_fraud_signal(assessment, authorization)
    strict = replace(DEFAULT_CONFIG, medium_threshold=60, high_threshold=80)

    with pytest.raises(ValueError, match="does not match risk_score"):
        reconcile_fraud_signals([authorization], events, strict)


@pytest.mark.parametrize(
    "mutate,message",
    [
        (lambda e: e["payload"].update(original_transaction_id="txn-x"),
         "different original"),
        (lambda e: e.update(correlation_id="corr-x"),
         "original correlation_id"),
        (lambda e: e.update(transaction_id="txn-signal-001"),
         "own transaction_id"),
        (lambda e: e.update(event_timestamp="2026-12-19T10:00:00+00:00"),
         "cannot precede"),
        (lambda e: e["payload"].update(risk_level="LOW"), "MEDIUM or HIGH"),
        (lambda e: e["payload"].update(risk_level="HIGH"),
         "does not match risk_score"),
        (lambda e: e["payload"].update(risk_score=250), "risk_score"),
        (lambda e: e["payload"].update(rules_triggered=[]), "list the rules"),
        (lambda e: e.update(event_type="CAPTURE_COMPLETED"),
         "Only fraud signal events"),
    ],
)
def test_reconcile_detects_tampering(
    assessment, authorization, mutate, message
):
    (event,) = create_fraud_signal(assessment, authorization)
    mutate(event)

    with pytest.raises(ValueError, match=message):
        reconcile_fraud_signals([authorization], [event])


def test_reconcile_rejects_two_signals_and_empty_inputs(
    assessment, authorization
):
    (event,) = create_fraud_signal(assessment, authorization)

    with pytest.raises(ValueError, match="only one fraud signal"):
        reconcile_fraud_signals([authorization], [event, deepcopy(event)])

    with pytest.raises(ValueError, match="non-empty list"):
        reconcile_fraud_signals([authorization], [])

    with pytest.raises(ValueError, match="non-empty list"):
        reconcile_fraud_signals([], [event])

    with pytest.raises(ValueError, match="exactly one authorization"):
        reconcile_fraud_signals([authorization, authorization], [event])


# ---------------------------------- timing --------------------------------

def test_fraud_analysis_stage_has_a_default_range():
    assert "fraud_analysis" in STAGES

    low, high = LifecycleTiming().range_for("fraud_analysis")
    delay = sample_delay("txn-1", "fraud_analysis", 4)

    assert low <= delay <= high
    assert sample_delay("txn-1", "fraud_analysis", 4, NO_DELAY_TIMING) == (
        timedelta(0)
    )

    with pytest.raises(ValueError, match="fraud_analysis_delay"):
        LifecycleTiming(
            fraud_analysis_delay=(timedelta(minutes=5), timedelta(0))
        )


# -------------------------------- generator -------------------------------

@pytest.fixture(scope="module")
def scored():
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

    payments = []

    for transaction in transactions:
        decision = authorize_transaction(transaction)
        payment = [decision]

        if decision["event_type"] == "AUTHORIZATION_APPROVED":
            payment.append(capture_transaction(transaction, decision))

        payments.append(payment)

    return payments, score_transactions(transactions), labels


def test_one_signal_for_every_medium_or_high_assessment(scored):
    payments, assessments, _ = scored

    signals = generate_fraud_signals(payments, assessments, seed=1)

    expected = {
        a["transaction_id"] for a in assessments if a["risk_level"] != "LOW"
    }

    assert expected
    assert {
        s["payload"]["original_transaction_id"] for s in signals
    } == expected
    assert len(signals) == len(expected)


def test_generated_signals_reconcile_and_match_the_schema(scored):
    payments, assessments, _ = scored
    by_id = {p[0]["transaction_id"]: p for p in payments}
    validator = Draft202012Validator(
        json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    )

    for signal in generate_fraud_signals(payments, assessments, seed=2):
        assert not errors(validator, signal)
        validate_transaction_lifecycle([signal])
        assert reconcile_fraud_signals(
            by_id[signal["payload"]["original_transaction_id"]], [signal]
        )["reconciled"]


def test_generation_is_reproducible_and_ids_are_unique(scored):
    payments, assessments, _ = scored

    first = generate_fraud_signals(payments, assessments, seed=3)

    assert first == generate_fraud_signals(payments, assessments, seed=3)
    assert first != generate_fraud_signals(payments, assessments, seed=4)
    assert len({e["event_id"] for e in first}) == len(first)
    assert len({e["transaction_id"] for e in first}) == len(first)


def test_signals_follow_their_authorization_by_the_sampled_delay(scored):
    payments, assessments, _ = scored
    by_id = {p[0]["transaction_id"]: p[0] for p in payments}

    low, high = LifecycleTiming().range_for("fraud_analysis")

    for signal in generate_fraud_signals(payments, assessments, seed=5):
        decision = by_id[signal["payload"]["original_transaction_id"]]
        gap = (
            datetime.fromisoformat(signal["event_timestamp"])
            - datetime.fromisoformat(decision["event_timestamp"])
        )

        assert low <= gap <= high + timedelta(milliseconds=1)


def test_no_delay_timing_is_accepted(scored):
    payments, assessments, _ = scored

    assert generate_fraud_signals(
        payments[:200], assessments, seed=6, timing=NO_DELAY_TIMING
    ) is not None


def test_generator_rejects_bad_inputs(scored):
    payments, assessments, _ = scored

    with pytest.raises(ValueError, match="list of event lists"):
        generate_fraud_signals("nope", assessments)

    with pytest.raises(ValueError, match="must be a list"):
        generate_fraud_signals(payments, "nope")

    with pytest.raises(ValueError, match="non-empty event list"):
        generate_fraud_signals([[]], assessments)

    with pytest.raises(ValueError, match="exactly one authorization"):
        generate_fraud_signals([[payments[0][1]]], assessments)

    with pytest.raises(ValueError, match="No assessment"):
        generate_fraud_signals(payments[:5], assessments[100:])
