import json
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from simulation.authentication.config import (
    CHALLENGE_METHODS,
    DEFAULT_AUTH_CONFIG,
    AuthenticationConfig,
)
from simulation.authentication.engine import (
    create_authentication_events,
    decide_authentication,
    reconcile_authentication,
)
from simulation.authentication.evaluation import summarize_authentication
from simulation.authentication.generator import generate_authentication
from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.cards.generator import generate_cards
from simulation.clearing.engine import clear_capture
from simulation.customers.generator import generate_customers
from simulation.fraud.detector import score_transactions
from simulation.fraud.scenarios import inject_fraud
from simulation.merchants.generator import generate_merchants
from simulation.merchants.terminals import generate_merchant_terminals
from simulation.settlement.engine import settle_clearing
from simulation.transactions.event_types import PRE_AUTHORIZATION_TYPES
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
        "transaction_id": "txn-authn-001",
        "issuer_id": "iss-001",
        "amount_minor": 12550,
        "currency_code": "USD",
        "currency_exponent": 2,
        "is_cross_border": False,
        "channel": "ECOMMERCE",
        "transaction_status": "PENDING_AUTHORIZATION",
        "transaction_timestamp": "2026-12-19T10:00:00+00:00",
    }


def assessment_for(transaction, score):
    level = "HIGH" if score >= 70 else "MEDIUM" if score >= 40 else "LOW"
    return {
        "transaction_id": transaction["transaction_id"],
        "risk_score": score,
        "risk_level": level,
        "rules_triggered": [],
        "model_version": "rules-v1",
    }


# Never sample low-risk purchases unless a test asks for it.
NO_SAMPLE = AuthenticationConfig(low_risk_challenge_rate=0.0)


def decide(transaction, score, config=NO_SAMPLE, seed=0):
    return decide_authentication(
        transaction, assessment_for(transaction, score), seed, config
    )


def challenge_events(transaction, outcome="SUCCEEDED", delay=timedelta(seconds=20)):
    decision = decide(transaction, 55)
    decision["challenge_outcome"] = outcome
    return create_authentication_events(transaction, decision, delay)


def errors(validator, event):
    return list(validator.iter_errors(event))


# --------------------------------- config ---------------------------------

def test_defaults_are_valid_and_match_the_fraud_levels():
    assert DEFAULT_AUTH_CONFIG.challenge_threshold == 40
    assert DEFAULT_AUTH_CONFIG.decline_threshold == 70
    assert set(dict(DEFAULT_AUTH_CONFIG.method_weights)) == set(CHALLENGE_METHODS)


@pytest.mark.parametrize("overrides", [
    {"challenge_threshold": 0},
    {"challenge_threshold": 70, "decline_threshold": 70},
    {"decline_threshold": 101},
    {"challenge_threshold": True},
    {"exempt_card_present": "yes"},
    {"low_value_exemption_major": -1},
    {"low_value_exemption_major": 1.5},
    {"low_risk_challenge_rate": 1.1},
    {"success_probability": -0.1},
    {"success_probability": 0.8, "failure_probability": 0.3},
    {"method_weights": ()},
    {"method_weights": (("CARRIER_PIGEON", 1),)},
    {"method_weights": (("SMS_OTP", 1), ("SMS_OTP", 2))},
    {"method_weights": (("SMS_OTP", 0),)},
    {"challenge_timeout": timedelta(0)},
    {"challenge_timeout": 300},
])
def test_invalid_config_is_rejected(overrides):
    with pytest.raises(ValueError):
        AuthenticationConfig(**overrides)


def test_config_is_frozen():
    with pytest.raises(Exception):
        DEFAULT_AUTH_CONFIG.challenge_threshold = 10


# -------------------------------- decisions -------------------------------

def test_low_risk_is_frictionless(transaction):
    decision = decide(transaction, 10)

    assert decision["action"] == "FRICTIONLESS"
    assert decision["reason"] == "LOW_RISK"
    assert decision["challenge_method"] is None
    assert decision["challenge_outcome"] is None


def test_medium_risk_is_challenged(transaction):
    decision = decide(transaction, 40)

    assert decision["action"] == "CHALLENGE"
    assert decision["reason"] == "RISK_CHALLENGE"
    assert decision["challenge_method"] in CHALLENGE_METHODS
    assert decision["challenge_outcome"] in {"SUCCEEDED", "FAILED", "EXPIRED"}


def test_high_risk_is_declined_without_a_challenge(transaction):
    decision = decide(transaction, 70)

    assert decision["action"] == "DECLINE"
    assert decision["reason"] == "HIGH_RISK"
    assert decision["challenge_method"] is None


def test_threshold_boundaries(transaction):
    assert decide(transaction, 39)["action"] == "FRICTIONLESS"
    assert decide(transaction, 40)["action"] == "CHALLENGE"
    assert decide(transaction, 69)["action"] == "CHALLENGE"
    assert decide(transaction, 70)["action"] == "DECLINE"


def test_thresholds_are_configurable(transaction):
    strict = AuthenticationConfig(
        challenge_threshold=10, decline_threshold=20, low_risk_challenge_rate=0.0
    )

    assert decide(transaction, 15, strict)["action"] == "CHALLENGE"
    assert decide(transaction, 20, strict)["action"] == "DECLINE"


def test_card_present_medium_risk_is_exempt(transaction):
    transaction["channel"] = "POS"

    decision = decide(transaction, 55)

    assert decision["action"] == "FRICTIONLESS"
    assert decision["reason"] == "EXEMPT_CARD_PRESENT"
    assert decision["exemption"] == "CARD_PRESENT"


def test_low_value_medium_risk_is_exempt(transaction):
    transaction["amount_minor"] = 3000  # 30.00, the limit

    decision = decide(transaction, 55)

    assert decision["action"] == "FRICTIONLESS"
    assert decision["exemption"] == "LOW_VALUE"

    transaction["amount_minor"] = 3001

    assert decide(transaction, 55)["action"] == "CHALLENGE"


def test_low_value_limit_respects_the_currency_exponent(transaction):
    transaction["currency_code"] = "JPY"
    transaction["currency_exponent"] = 0
    transaction["amount_minor"] = 30

    assert decide(transaction, 55)["exemption"] == "LOW_VALUE"

    transaction["amount_minor"] = 31

    assert decide(transaction, 55)["action"] == "CHALLENGE"


def test_high_risk_is_never_exempt(transaction):
    transaction["channel"] = "POS"
    transaction["amount_minor"] = 100

    decision = decide(transaction, 90)

    assert decision["action"] == "DECLINE"
    assert decision["exemption"] is None


def test_exemptions_can_be_turned_off(transaction):
    transaction["channel"] = "POS"
    transaction["amount_minor"] = 100
    strict = AuthenticationConfig(
        exempt_card_present=False,
        low_value_exemption_major=0,
        low_risk_challenge_rate=0.0,
    )

    assert decide(transaction, 55, strict)["action"] == "CHALLENGE"


def test_low_risk_sampling_challenges_only_the_configured_share(transaction):
    always = AuthenticationConfig(low_risk_challenge_rate=1.0)
    never = AuthenticationConfig(low_risk_challenge_rate=0.0)

    sampled = decide(transaction, 5, always)

    assert sampled["action"] == "CHALLENGE"
    assert sampled["reason"] == "SAMPLED_CHALLENGE"
    assert decide(transaction, 5, never)["action"] == "FRICTIONLESS"


def test_sampling_never_challenges_exempt_transactions(transaction):
    always = AuthenticationConfig(low_risk_challenge_rate=1.0)
    transaction["channel"] = "POS"

    assert decide(transaction, 5, always)["action"] == "FRICTIONLESS"

    transaction["channel"] = "ECOMMERCE"
    transaction["amount_minor"] = 500

    assert decide(transaction, 5, always)["action"] == "FRICTIONLESS"


def test_decisions_are_reproducible_and_seed_dependent(transaction):
    always = AuthenticationConfig(
        low_risk_challenge_rate=0.0, success_probability=0.4, failure_probability=0.4
    )

    assert decide(transaction, 55, always, seed=3) == decide(
        transaction, 55, always, seed=3
    )

    outcomes = set()
    for seed in range(60):
        d = decide(transaction, 55, always, seed=seed)
        outcomes.add((d["challenge_method"], d["challenge_outcome"]))

    assert len(outcomes) > 3


def test_certain_outcomes(transaction):
    ok = AuthenticationConfig(success_probability=1.0, failure_probability=0.0)
    bad = AuthenticationConfig(success_probability=0.0, failure_probability=1.0)
    gone = AuthenticationConfig(success_probability=0.0, failure_probability=0.0)

    assert decide(transaction, 55, ok)["challenge_outcome"] == "SUCCEEDED"
    assert decide(transaction, 55, bad)["challenge_outcome"] == "FAILED"
    assert decide(transaction, 55, gone)["challenge_outcome"] == "EXPIRED"


def test_decision_contains_no_secrets(transaction):
    decision = decide(transaction, 55)
    text = json.dumps(decision).lower()

    for word in ("otp_code", "pin", "cvv", "password", "passcode"):
        assert word not in decision
    assert "cvv" not in text


def test_invalid_inputs_are_rejected(transaction):
    good = assessment_for(transaction, 55)

    with pytest.raises(ValueError):
        decide_authentication("x", good)
    with pytest.raises(ValueError):
        decide_authentication({"transaction_id": "t"}, good)
    with pytest.raises(ValueError):
        decide_authentication(transaction, {**good, "transaction_id": "other"})
    with pytest.raises(ValueError):
        decide_authentication(transaction, {**good, "risk_score": 101})
    with pytest.raises(ValueError):
        decide_authentication(transaction, {**good, "risk_score": True})
    with pytest.raises(ValueError):
        decide_authentication(transaction, {**good, "risk_level": "SEVERE"})
    with pytest.raises(ValueError):
        decide_authentication(transaction, good, config={})
    with pytest.raises(ValueError):
        decide_authentication({**transaction, "amount_minor": 0}, good)
    with pytest.raises(ValueError):
        decide_authentication({**transaction, "currency_exponent": 9}, good)


# --------------------------------- events ---------------------------------

def test_events_have_the_expected_shape(transaction):
    requested, outcome = challenge_events(transaction)

    assert requested["event_type"] == "AUTHENTICATION_CHALLENGE_REQUESTED"
    assert outcome["event_type"] == "AUTHENTICATION_SUCCEEDED"
    assert [requested["event_sequence"], outcome["event_sequence"]] == [1, 2]

    for event in (requested, outcome):
        assert event["transaction_id"] == "txn-authn-001"
        assert event["correlation_id"] == "corr-txn-authn-001"
        assert event["schema_version"] == "1.1"
        assert event["source_system"] == "authentication_service"
        assert event["payload"]["authentication_id"] == "authn-txn-authn-001"

    assert requested["payload"]["authentication_status"] == "PENDING"
    assert outcome["payload"]["authentication_status"] == "SUCCEEDED"
    assert requested["payload"]["risk_score"] == 55


@pytest.mark.parametrize("outcome,event_type", [
    ("SUCCEEDED", "AUTHENTICATION_SUCCEEDED"),
    ("FAILED", "AUTHENTICATION_FAILED"),
    ("EXPIRED", "AUTHENTICATION_EXPIRED"),
])
def test_every_outcome_is_schema_valid(validator, transaction, outcome, event_type):
    events = challenge_events(transaction, outcome)

    assert events[1]["event_type"] == event_type

    for event in events:
        assert errors(validator, event) == []


def test_event_timing(transaction):
    requested, answered = challenge_events(
        transaction, delay=timedelta(seconds=20)
    )

    start = datetime.fromisoformat(transaction["transaction_timestamp"])

    assert datetime.fromisoformat(requested["event_timestamp"]) == start + timedelta(milliseconds=1)
    assert (
        datetime.fromisoformat(answered["event_timestamp"])
        - datetime.fromisoformat(requested["event_timestamp"])
        == timedelta(seconds=20, milliseconds=1)
    )


def test_expired_challenge_lasts_the_timeout_not_the_sampled_delay(transaction):
    requested, expired = challenge_events(
        transaction, "EXPIRED", delay=timedelta(seconds=5)
    )

    gap = (
        datetime.fromisoformat(expired["event_timestamp"])
        - datetime.fromisoformat(requested["event_timestamp"])
    )

    assert gap == DEFAULT_AUTH_CONFIG.challenge_timeout + timedelta(milliseconds=1)


def test_event_ids_are_deterministic_and_distinct(transaction):
    first = challenge_events(transaction)
    second = challenge_events(transaction)

    assert first == second
    assert first[0]["event_id"] != first[1]["event_id"]


def test_only_challenge_decisions_produce_events(transaction):
    for score in (5, 90):
        decision = decide(transaction, score)

        with pytest.raises(ValueError):
            create_authentication_events(transaction, decision)


def test_event_creation_rejects_bad_input(transaction):
    decision = decide(transaction, 55)

    with pytest.raises(ValueError):
        create_authentication_events(transaction, {**decision, "transaction_id": "x"})
    with pytest.raises(ValueError):
        create_authentication_events(transaction, {**decision, "challenge_outcome": "MAYBE"})
    with pytest.raises(ValueError):
        create_authentication_events(transaction, {**decision, "challenge_method": None})
    with pytest.raises(ValueError):
        create_authentication_events(transaction, decision, delay=-timedelta(seconds=1))
    with pytest.raises(ValueError):
        create_authentication_events(transaction, decision, delay=5)


def test_payload_rejects_secrets_and_unknown_fields(validator, transaction):
    event = challenge_events(transaction)[0]

    for extra in ("otp_code", "pin", "cvv"):
        bad = deepcopy(event)
        bad["payload"][extra] = "123456"

        assert errors(validator, bad)


def test_schema_rejects_mismatched_status_and_method(validator, transaction):
    requested, succeeded = challenge_events(transaction)

    bad = deepcopy(succeeded)
    bad["payload"]["authentication_status"] = "FAILED"
    assert errors(validator, bad)

    bad = deepcopy(requested)
    bad["payload"]["challenge_method"] = "CARRIER_PIGEON"
    assert errors(validator, bad)

    bad = deepcopy(requested)
    bad["schema_version"] = "1.0"
    assert errors(validator, bad)

    bad = deepcopy(requested)
    del bad["payload"]["risk_score"]
    assert errors(validator, bad)


# ----------------------------- lifecycle & auth ----------------------------

def full_payment(transaction, outcome="SUCCEEDED"):
    pre = challenge_events(transaction, outcome)
    authorization = authorize_transaction(transaction, pre_authorization_events=pre)
    capture = capture_transaction(transaction, authorization)
    clearing = clear_capture(capture)
    settlement = settle_clearing(clearing)

    return [*pre, authorization, capture, clearing, settlement]


def test_challenged_payment_completes_and_validates(validator, transaction):
    events = full_payment(transaction)

    validate_transaction_lifecycle(events)

    assert reconcile_payment_lifecycle(events)["outcome"] == "SETTLED"
    assert [e["event_sequence"] for e in events] == [1, 2, 3, 4, 5, 6]

    for event in events:
        assert errors(validator, event) == []


def test_a_successful_challenge_does_not_guarantee_approval(transaction):
    pre = challenge_events(transaction, "SUCCEEDED")
    transaction["amount_minor"] = 6_000_000  # above the issuer limit

    authorization = authorize_transaction(
        transaction, pre_authorization_events=pre
    )

    assert authorization["event_type"] == "AUTHORIZATION_DECLINED"
    validate_transaction_lifecycle([*pre, authorization])


def test_reconcile_authentication_reports_the_challenge(transaction):
    events = challenge_events(transaction, "FAILED", delay=timedelta(seconds=12))
    authorization = authorize_transaction(
        transaction, pre_authorization_events=events
    )

    result = reconcile_authentication(events, authorization)

    assert result["outcome"] == "FAILED"
    assert result["transaction_id"] == "txn-authn-001"
    assert result["duration_seconds"] == 12.001
    assert result["reconciled"] is True
    assert reconcile_authentication(list(reversed(events)))["outcome"] == "FAILED"


def test_lifecycle_rejects_a_challenge_without_an_outcome(transaction):
    pre = challenge_events(transaction)
    authorization = authorize_transaction(
        transaction, pre_authorization_events=pre[:1]
    )

    with pytest.raises(ValueError, match="authentication sequence"):
        validate_transaction_lifecycle([pre[0], authorization])


def test_lifecycle_rejects_an_outcome_without_a_request(transaction):
    pre = challenge_events(transaction)
    only_outcome = [{**pre[1], "event_sequence": 1}]
    authorization = authorize_transaction(
        transaction, pre_authorization_events=only_outcome
    )

    with pytest.raises(ValueError, match="authentication sequence"):
        validate_transaction_lifecycle([*only_outcome, authorization])


def test_lifecycle_rejects_two_outcomes(transaction):
    pre = challenge_events(transaction, "FAILED")
    second = {**challenge_events(transaction, "SUCCEEDED")[1], "event_sequence": 3}
    second["event_timestamp"] = "2026-12-19T10:05:00.000000+00:00"
    authorization = {
        **authorize_transaction(transaction, pre_authorization_events=pre),
        "event_sequence": 4,
        "event_timestamp": "2026-12-19T10:06:00.000000+00:00",
    }

    with pytest.raises(ValueError, match="authentication sequence"):
        validate_transaction_lifecycle([*pre, second, authorization])


@pytest.mark.parametrize("mutate,message", [
    (lambda e: e[1]["payload"].update(authentication_status="FAILED"), "status"),
    (lambda e: e[1]["payload"].update(challenge_method="APP_PUSH") if e[0]["payload"]["challenge_method"] != "APP_PUSH" else e[1]["payload"].update(challenge_method="SMS_OTP"), "challenge_method"),
    (lambda e: e[1]["payload"].update(authentication_id="authn-other"), "authentication_id"),
    (lambda e: e[1]["payload"].update(risk_score=1), "risk_score"),
    (lambda e: e[1].update(correlation_id="corr-other"), "correlation_id"),
    (lambda e: e[1].update(transaction_id="txn-other"), "transaction_id"),
    (lambda e: e[1].update(event_timestamp=e[0]["event_timestamp"]), "follow"),
    (lambda e: e[1].update(event_sequence=5), "sequences"),
])
def test_reconcile_rejects_inconsistent_events(transaction, mutate, message):
    events = deepcopy(challenge_events(transaction))
    mutate(events)

    with pytest.raises(ValueError, match=message):
        reconcile_authentication(events)


def test_reconcile_rejects_misplaced_authorization(transaction):
    events = challenge_events(transaction)
    authorization = authorize_transaction(
        transaction, pre_authorization_events=events
    )

    with pytest.raises(ValueError, match="sequence 3"):
        reconcile_authentication(events, {**authorization, "event_sequence": 1})
    with pytest.raises(ValueError, match="different"):
        reconcile_authentication(events, {**authorization, "transaction_id": "x"})
    with pytest.raises(ValueError, match="follow"):
        reconcile_authentication(
            events,
            {**authorization, "event_timestamp": events[1]["event_timestamp"]},
        )
    with pytest.raises(ValueError):
        reconcile_authentication([])
    with pytest.raises(ValueError):
        reconcile_authentication([{"event_type": "CAPTURE_COMPLETED"}])


# ---------------------------------- timing --------------------------------

def test_authentication_is_a_timing_stage():
    assert "authentication" in STAGES

    delay = sample_delay("txn-1", "authentication", 1)

    assert timedelta(seconds=5) <= delay <= timedelta(seconds=90)
    assert delay == sample_delay("txn-1", "authentication", 1)
    assert sample_delay("txn-1", "authentication", 1, NO_DELAY_TIMING) == timedelta(0)


def test_authentication_delay_range_is_validated():
    with pytest.raises(ValueError):
        LifecycleTiming(authentication_delay=(timedelta(seconds=9), timedelta(seconds=1)))


def test_pre_auth_event_types_are_all_covered():
    assert PRE_AUTHORIZATION_TYPES == {
        "AUTHENTICATION_CHALLENGE_REQUESTED",
        "AUTHENTICATION_SUCCEEDED",
        "AUTHENTICATION_FAILED",
        "AUTHENTICATION_EXPIRED",
    }


# -------------------------------- generator -------------------------------

@pytest.fixture(scope="module")
def batch():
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
    assessments = score_transactions(transactions)
    decisions, events = generate_authentication(
        transactions, assessments, seed=7
    )

    return transactions, labels, assessments, decisions, events


def test_one_decision_per_transaction_in_order(batch):
    transactions, _, _, decisions, _ = batch

    assert [d["transaction_id"] for d in decisions] == [
        t["transaction_id"] for t in transactions
    ]


def test_events_exist_only_for_challenged_transactions(batch):
    _, _, _, decisions, events = batch
    challenged = {d["transaction_id"] for d in decisions if d["action"] == "CHALLENGE"}

    assert set(events) == challenged
    assert challenged


def test_generated_events_are_valid_and_reconcile(batch, validator):
    _, _, _, _, events = batch

    for pre in events.values():
        for event in pre:
            assert errors(validator, event) == []

        assert reconcile_authentication(pre)["reconciled"]


def test_every_challenged_payment_has_a_valid_lifecycle(batch):
    transactions, _, _, _, events = batch
    by_id = {t["transaction_id"]: t for t in transactions}

    for transaction_id, pre in list(events.items())[:40]:
        authorization = authorize_transaction(
            by_id[transaction_id], pre_authorization_events=pre
        )

        validate_transaction_lifecycle([*pre, authorization])
        reconcile_authentication(pre, authorization)


def test_generation_is_reproducible_and_seed_dependent(batch):
    transactions, _, assessments, decisions, events = batch

    again = generate_authentication(transactions, assessments, seed=7)
    other = generate_authentication(transactions, assessments, seed=8)

    assert again == (decisions, events)
    assert other[0] != decisions


def test_challenge_rate_is_small(batch):
    _, _, _, decisions, _ = batch
    summary = summarize_authentication(decisions)

    assert summary["challenge_rate"] < 0.05
    assert summary["frictionless_rate"] > 0.9
    assert summary["decline_rate"] < 0.05


def test_exemptions_are_used(batch):
    _, _, _, decisions, _ = batch
    summary = summarize_authentication(decisions)

    assert summary["exemptions"].get("CARD_PRESENT", 0) > 0


def test_fraud_meets_far_more_friction_than_genuine_spending(batch):
    _, labels, _, decisions, _ = batch
    fraud = summarize_authentication(decisions, labels)["fraud"]

    assert fraud["fraud_friction_rate"] > 0.5
    assert fraud["genuine_friction_rate"] < 0.05
    assert fraud["fraud_friction_rate"] > 10 * fraud["genuine_friction_rate"]


def test_high_risk_transactions_are_all_declined_and_never_challenged(batch):
    _, _, _, decisions, events = batch

    for decision in decisions:
        if decision["risk_score"] >= 70:
            assert decision["action"] == "DECLINE"
            assert decision["transaction_id"] not in events


def test_challenge_outcomes_are_mostly_successful(batch):
    _, _, _, decisions, _ = batch
    summary = summarize_authentication(decisions)

    assert 0.75 < summary["challenge_success_rate"] <= 1.0


def test_generator_rejects_bad_input(batch):
    transactions, _, assessments, _, _ = batch

    with pytest.raises(ValueError):
        generate_authentication("x", assessments)
    with pytest.raises(ValueError):
        generate_authentication(transactions, "x")
    with pytest.raises(ValueError, match="No assessment"):
        generate_authentication(transactions, assessments[1:])


# -------------------------------- evaluation ------------------------------

def decision(transaction_id, action, reason="LOW_RISK", exemption=None, outcome=None):
    return {
        "transaction_id": transaction_id,
        "action": action,
        "reason": reason,
        "exemption": exemption,
        "risk_score": 0,
        "risk_level": "LOW",
        "challenge_method": "SMS_OTP" if outcome else None,
        "challenge_outcome": outcome,
    }


def test_summary_counts_and_rates():
    decisions = [
        decision("a", "FRICTIONLESS"),
        decision("b", "FRICTIONLESS", "EXEMPT_LOW_VALUE", "LOW_VALUE"),
        decision("c", "CHALLENGE", "RISK_CHALLENGE", outcome="SUCCEEDED"),
        decision("d", "CHALLENGE", "RISK_CHALLENGE", outcome="FAILED"),
        decision("e", "DECLINE", "HIGH_RISK"),
    ]
    labels = [
        {"transaction_id": t, "is_fraud": f}
        for t, f in [("a", True), ("b", False), ("c", False), ("d", True), ("e", True)]
    ]

    summary = summarize_authentication(decisions, labels)

    assert summary["actions"] == {"FRICTIONLESS": 2, "CHALLENGE": 2, "DECLINE": 1}
    assert summary["challenge_rate"] == 0.4
    assert summary["decline_rate"] == 0.2
    assert summary["exemptions"] == {"LOW_VALUE": 1}
    assert summary["outcomes"] == {"SUCCEEDED": 1, "FAILED": 1, "EXPIRED": 0}
    assert summary["challenge_success_rate"] == 0.5
    assert summary["fraud"] == {
        "fraud_transactions": 3,
        "fraud_friction_rate": 0.6667,
        "fraud_frictionless": 1,
        "genuine_transactions": 2,
        "genuine_friction_rate": 0.5,
    }


def test_summary_of_nothing_has_undefined_rates():
    summary = summarize_authentication([])

    assert summary["challenge_rate"] is None
    assert summary["challenge_success_rate"] is None


def test_summary_rejects_bad_input():
    with pytest.raises(ValueError):
        summarize_authentication("x")
    with pytest.raises(ValueError, match="Duplicate"):
        summarize_authentication([decision("a", "FRICTIONLESS")] * 2)
    with pytest.raises(ValueError, match="same transactions"):
        summarize_authentication(
            [decision("a", "FRICTIONLESS")],
            [{"transaction_id": "b", "is_fraud": False}],
        )
    with pytest.raises(ValueError):
        summarize_authentication([decision("a", "FRICTIONLESS")], "x")
