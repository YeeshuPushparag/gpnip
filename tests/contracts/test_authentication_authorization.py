import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from simulation.authentication.config import AuthenticationConfig
from simulation.authentication.engine import (
    create_authentication_events,
    decide_authentication,
    reconcile_authentication,
)
from simulation.authentication.generator import generate_authentication
from simulation.authorization.engine import (
    authorize_transaction,
    authorize_transactions,
)
from simulation.cards.generator import generate_cards
from simulation.customers.generator import generate_customers
from simulation.fraud.detector import score_transactions
from simulation.fraud.scenarios import inject_fraud
from simulation.merchants.generator import generate_merchants
from simulation.merchants.terminals import generate_merchant_terminals
from simulation.transactions.generator import generate_transactions
from simulation.transactions.lifecycle import validate_transaction_lifecycle
from simulation.transactions.reconciliation import reconcile_payment_lifecycle

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "schemas" / "events" / "payment-event.schema.json"
)
AS_OF = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
NO_SAMPLE = AuthenticationConfig(low_risk_challenge_rate=0.0)


@pytest.fixture
def transaction():
    return {
        "transaction_id": "txn-integ-001",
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


def run(transaction, score, outcome=None):
    """Decide, create events, authorize. Returns (decision, pre, authorization)."""
    decision = decide_authentication(
        transaction, assessment_for(transaction, score), 0, NO_SAMPLE
    )

    pre = None

    if decision["action"] == "CHALLENGE":
        if outcome:
            decision["challenge_outcome"] = outcome

        pre = create_authentication_events(
            transaction, decision, timedelta(seconds=15)
        )

    authorization = authorize_transaction(
        transaction,
        pre_authorization_events=pre,
        authentication_decision=decision,
    )

    return decision, pre, authorization


# ------------------------------- single payment ----------------------------

def test_low_risk_payment_is_approved_with_no_authentication_events(transaction):
    decision, pre, authorization = run(transaction, 5)

    assert decision["action"] == "FRICTIONLESS"
    assert pre is None
    assert authorization["event_type"] == "AUTHORIZATION_APPROVED"
    assert authorization["event_sequence"] == 1


def test_successful_challenge_is_then_approved_by_the_issuer(transaction):
    _, pre, authorization = run(transaction, 55, "SUCCEEDED")

    assert authorization["event_type"] == "AUTHORIZATION_APPROVED"
    assert authorization["event_sequence"] == 3
    assert reconcile_authentication(pre, authorization)["outcome"] == "SUCCEEDED"


def test_successful_challenge_does_not_override_issuer_rules(transaction):
    transaction["amount_minor"] = 6_000_000

    _, _, authorization = run(transaction, 55, "SUCCEEDED")

    assert authorization["event_type"] == "AUTHORIZATION_DECLINED"
    assert authorization["payload"]["response_code"] == "61"


@pytest.mark.parametrize("outcome", ["FAILED", "EXPIRED"])
def test_failed_or_expired_challenge_declines_the_payment(transaction, outcome):
    _, pre, authorization = run(transaction, 55, outcome)

    assert authorization["event_type"] == "AUTHORIZATION_DECLINED"
    assert authorization["payload"]["response_code"] == "05"
    assert authorization["payload"]["authorization_status"] == "DECLINED"
    assert authorization["event_sequence"] == 3
    assert reconcile_authentication(pre, authorization)["outcome"] == outcome


def test_high_risk_decision_declines_as_suspected_fraud(transaction):
    decision, pre, authorization = run(transaction, 90)

    assert decision["action"] == "DECLINE"
    assert pre is None
    assert authorization["event_type"] == "AUTHORIZATION_DECLINED"
    assert authorization["payload"]["response_code"] == "59"
    assert authorization["event_sequence"] == 1


def test_declined_payment_has_a_valid_terminal_lifecycle(transaction):
    for score, outcome in ((90, None), (55, "FAILED"), (55, "EXPIRED")):
        _, pre, authorization = run(transaction, score, outcome)
        events = [*(pre or []), authorization]

        validate_transaction_lifecycle(events)

        assert reconcile_payment_lifecycle(events)["outcome"] == "DECLINED"


def test_authorization_events_are_schema_valid(transaction):
    validator = Draft202012Validator(
        json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    )

    for score, outcome in ((90, None), (55, "FAILED"), (55, "SUCCEEDED"), (5, None)):
        _, pre, authorization = run(transaction, score, outcome)

        for event in [*(pre or []), authorization]:
            assert list(validator.iter_errors(event)) == []


def test_without_a_decision_behaviour_is_unchanged(transaction):
    assert (
        authorize_transaction(transaction)["event_type"]
        == "AUTHORIZATION_APPROVED"
    )


def test_failed_events_decline_even_without_a_decision(transaction):
    decision = decide_authentication(
        transaction, assessment_for(transaction, 55), 0, NO_SAMPLE
    )
    decision["challenge_outcome"] = "FAILED"
    pre = create_authentication_events(transaction, decision)

    authorization = authorize_transaction(transaction, pre_authorization_events=pre)

    assert authorization["payload"]["response_code"] == "05"


def test_decision_and_events_must_agree(transaction):
    decision, pre, _ = run(transaction, 55, "SUCCEEDED")
    frictionless = {**decision, "action": "FRICTIONLESS"}
    wrong_outcome = {**decision, "challenge_outcome": "FAILED"}

    with pytest.raises(ValueError, match="disagree"):
        authorize_transaction(
            transaction, pre_authorization_events=pre,
            authentication_decision=frictionless,
        )

    with pytest.raises(ValueError, match="disagree"):
        authorize_transaction(
            transaction, pre_authorization_events=None,
            authentication_decision=decision,
        )

    with pytest.raises(ValueError, match="outcome disagree"):
        authorize_transaction(
            transaction, pre_authorization_events=pre,
            authentication_decision=wrong_outcome,
        )


def test_invalid_decisions_are_rejected(transaction):
    with pytest.raises(ValueError, match="another transaction"):
        authorize_transaction(
            transaction, authentication_decision={"transaction_id": "x"}
        )

    with pytest.raises(ValueError, match="Unknown"):
        authorize_transaction(
            transaction,
            authentication_decision={
                "transaction_id": transaction["transaction_id"],
                "action": "MAYBE",
            },
        )

    with pytest.raises(ValueError, match="object"):
        authorize_transaction(transaction, authentication_decision="x")


# --------------------------------- pipeline --------------------------------

@pytest.fixture(scope="module")
def pipeline():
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
    decisions, events = generate_authentication(transactions, assessments, seed=7)
    authorizations = authorize_transactions(
        transactions,
        authentication_decisions=decisions,
        authentication_events=events,
    )

    return transactions, labels, decisions, events, authorizations


def test_every_payment_has_a_valid_lifecycle(pipeline):
    _, _, _, events, authorizations = pipeline

    for authorization in authorizations:
        pre = events.get(authorization["transaction_id"], [])

        validate_transaction_lifecycle([*pre, authorization])


def test_every_decision_is_honoured(pipeline):
    _, _, decisions, events, authorizations = pipeline

    for decision, authorization in zip(decisions, authorizations):
        code = authorization["payload"]["response_code"]
        declined = authorization["event_type"] == "AUTHORIZATION_DECLINED"

        # Issuer rules (limits, currency) are checked first, so a payment the
        # authentication step would stop may carry an issuer code instead.
        issuer_codes = {"12", "13", "57", "61", "62"}

        if decision["action"] == "DECLINE":
            assert declined and code in {"59"} | issuer_codes
        elif decision["challenge_outcome"] in ("FAILED", "EXPIRED"):
            assert declined and code in {"05"} | issuer_codes
        elif decision["challenge_outcome"] == "SUCCEEDED":
            assert authorization["event_sequence"] == 3


def test_only_authentication_and_issuer_rules_decline(pipeline):
    _, _, decisions, _, authorizations = pipeline
    codes = {
        a["payload"]["response_code"]
        for a in authorizations
        if a["event_type"] == "AUTHORIZATION_DECLINED"
    }

    assert {"59", "05"} <= codes


def test_authentication_declines_hit_fraud_far_more_than_genuine(pipeline):
    _, labels, decisions, _, authorizations = pipeline
    is_fraud = {l["transaction_id"]: l["is_fraud"] for l in labels}

    def declined_share(want_fraud):
        group = [
            a for a in authorizations
            if is_fraud[a["transaction_id"]] == want_fraud
        ]
        declined = [
            a for a in group
            if a["event_type"] == "AUTHORIZATION_DECLINED"
            and a["payload"]["response_code"] in ("59", "05")
        ]
        return len(declined) / len(group)

    assert declined_share(True) > 0.3
    assert declined_share(False) < 0.01


def test_missing_decisions_are_rejected(pipeline):
    transactions, _, decisions, events, _ = pipeline

    with pytest.raises(ValueError, match="No authentication decision"):
        authorize_transactions(
            transactions, authentication_decisions=decisions[1:],
            authentication_events=events,
        )

    with pytest.raises(ValueError, match="need authentication_decisions"):
        authorize_transactions(transactions, authentication_events=events)
