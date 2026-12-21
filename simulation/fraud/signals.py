"""Fraud signal events.

A fraud signal is raised for a payment whose assessment is MEDIUM or HIGH risk.
Like refunds, reversals and disputes, it is its own transaction: it has its own
``transaction_id``, shares the payment's ``correlation_id`` and points back to
the payment through ``original_transaction_id``:

    FRAUD_SIGNAL_RAISED (sequence 1)

The signal is produced after the authorization decision, as the analytical
pipeline would, so its timestamp follows the authorization event. It carries the
risk score, level and the rules that fired, and never any ground-truth label.
"""
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

from simulation.fraud.config import (
    DEFAULT_CONFIG,
    SIGNAL_LEVELS,
    FraudConfig,
)
from simulation.fraud.detector import risk_level
from simulation.transactions.common import parse_timestamp, validate_delay
from simulation.transactions.event_types import (
    AUTHORIZATION_TYPES,
    FRAUD_SIGNAL_TYPES,
)
from simulation.transactions.timing import (
    DEFAULT_TIMING,
    LifecycleTiming,
    sample_delay,
)

SIGNAL_SCHEMA_VERSION = "1.1"
SIGNAL_SOURCE_SYSTEM = "fraud_engine"

_ONE_MILLISECOND = timedelta(milliseconds=1)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def create_fraud_signal(
    assessment: dict,
    authorization_event: dict,
    delay: timedelta = timedelta(0),
) -> list[dict]:
    """
    Create the FRAUD_SIGNAL_RAISED event for one assessment.

    assessment:
        One entry from ``score_transactions``; its level must be MEDIUM or HIGH.
    authorization_event:
        The payment's authorization decision (approved or declined).
    delay:
        Time between the authorization decision and the signal.

    Returns a list holding the one event.
    """
    validate_delay(delay, "delay")

    if not isinstance(assessment, dict):
        raise ValueError("assessment must be an object.")

    transaction_id = assessment.get("transaction_id")
    score = assessment.get("risk_score")
    level = assessment.get("risk_level")
    rules = assessment.get("rules_triggered")
    model_version = assessment.get("model_version")

    if not isinstance(transaction_id, str) or not transaction_id:
        raise ValueError("assessment has an invalid transaction_id.")

    if not _is_int(score) or not 0 <= score <= 100:
        raise ValueError("risk_score must be an integer from 0 to 100.")

    if level not in SIGNAL_LEVELS:
        raise ValueError(
            "Only MEDIUM and HIGH risk assessments raise a fraud signal."
        )

    if (
        not isinstance(rules, list)
        or not rules
        or not all(isinstance(r, str) and r for r in rules)
        or len(set(rules)) != len(rules)
    ):
        raise ValueError(
            "rules_triggered must be a non-empty list of unique rule names."
        )

    if not isinstance(model_version, str) or not model_version:
        raise ValueError("assessment has an invalid model_version.")

    if (
        not isinstance(authorization_event, dict)
        or authorization_event.get("event_type") not in AUTHORIZATION_TYPES
    ):
        raise ValueError(
            "authorization_event must be an authorization decision."
        )

    if authorization_event.get("transaction_id") != transaction_id:
        raise ValueError(
            "Assessment and authorization belong to different transactions."
        )

    signal_id = f"sig-{transaction_id}"

    raised_at = (
        parse_timestamp(
            authorization_event.get("event_timestamp"), "event_timestamp"
        )
        + delay
        + _ONE_MILLISECOND
    )

    return [{
        "event_id": str(
            uuid5(NAMESPACE_URL, f"gpnip:fraud-signal:{signal_id}")
        ),
        "transaction_id": f"fraud-signal-{transaction_id}",
        "correlation_id": authorization_event["correlation_id"],
        "event_type": "FRAUD_SIGNAL_RAISED",
        "event_timestamp": raised_at.isoformat(timespec="microseconds"),
        "event_sequence": 1,
        "schema_version": SIGNAL_SCHEMA_VERSION,
        "source_system": SIGNAL_SOURCE_SYSTEM,
        "payload": {
            "signal_id": signal_id,
            "original_transaction_id": transaction_id,
            "risk_score": score,
            "risk_level": level,
            "rules_triggered": list(rules),
            "model_version": model_version,
        },
    }]


def reconcile_fraud_signals(
    original_events: list[dict],
    signal_events: list[dict],
    config: FraudConfig = DEFAULT_CONFIG,
) -> dict:
    """
    Check a payment's fraud signal against the payment.

    ``config`` must be the one used for scoring, so the level can be checked
    against the score.
    """
    if not isinstance(original_events, list) or not original_events:
        raise ValueError("original_events must be a non-empty list.")

    if not isinstance(signal_events, list) or not signal_events:
        raise ValueError("signal_events must be a non-empty list.")

    decisions = [
        e for e in original_events
        if isinstance(e, dict) and e.get("event_type") in AUTHORIZATION_TYPES
    ]

    if len(decisions) != 1:
        raise ValueError(
            "Original transaction must have exactly one authorization."
        )

    decision = decisions[0]

    for event in signal_events:
        if (
            not isinstance(event, dict)
            or event.get("event_type") not in FRAUD_SIGNAL_TYPES
        ):
            raise ValueError("Only fraud signal events can be reconciled.")

    if len(signal_events) > 1:
        raise ValueError("A payment can carry only one fraud signal.")

    (event,) = signal_events
    payload = event.get("payload")

    if not isinstance(payload, dict):
        raise ValueError("Fraud signal needs an object payload.")

    if payload.get("original_transaction_id") != decision["transaction_id"]:
        raise ValueError(
            "Fraud signal references a different original transaction."
        )

    if event.get("transaction_id") == decision["transaction_id"]:
        raise ValueError("A fraud signal needs its own transaction_id.")

    if event.get("correlation_id") != decision["correlation_id"]:
        raise ValueError(
            "Fraud signal must share the original correlation_id."
        )

    if parse_timestamp(
        event.get("event_timestamp"), "event_timestamp"
    ) <= parse_timestamp(decision.get("event_timestamp"), "event_timestamp"):
        raise ValueError(
            "A fraud signal cannot precede the authorization decision."
        )

    score = payload.get("risk_score")

    if not _is_int(score) or not 0 <= score <= 100:
        raise ValueError("risk_score must be an integer from 0 to 100.")

    if payload.get("risk_level") not in SIGNAL_LEVELS:
        raise ValueError("Fraud signals are only raised for MEDIUM or HIGH.")

    if risk_level(score, config) != payload["risk_level"]:
        raise ValueError("risk_level does not match risk_score.")

    if not payload.get("rules_triggered"):
        raise ValueError("A fraud signal must list the rules that fired.")

    return {
        "original_transaction_id": decision["transaction_id"],
        "correlation_id": decision["correlation_id"],
        "signal_count": 1,
        "risk_score": score,
        "risk_level": payload["risk_level"],
        "rules_triggered": list(payload["rules_triggered"]),
        "reconciled": True,
    }


def generate_fraud_signals(
    payments: list[list[dict]],
    assessments: list[dict],
    seed: int = 0,
    timing: LifecycleTiming = DEFAULT_TIMING,
) -> list[dict]:
    """
    Raise a fraud signal for every payment assessed as MEDIUM or HIGH risk.

    payments:
        One list of lifecycle events per payment (authorization first).
    assessments:
        Output of ``score_transactions``; every payment needs one.
    """
    if not isinstance(payments, list):
        raise ValueError("payments must be a list of event lists.")

    if not isinstance(assessments, list):
        raise ValueError("assessments must be a list.")

    by_transaction = {a["transaction_id"]: a for a in assessments}

    events = []

    for payment in payments:
        if not isinstance(payment, list) or not payment:
            raise ValueError("Each payment must be a non-empty event list.")

        decisions = [
            e for e in payment if e.get("event_type") in AUTHORIZATION_TYPES
        ]

        if len(decisions) != 1:
            raise ValueError(
                "Each payment needs exactly one authorization decision."
            )

        decision = decisions[0]
        transaction_id = decision["transaction_id"]
        assessment = by_transaction.get(transaction_id)

        if assessment is None:
            raise ValueError(f"No assessment for transaction {transaction_id}.")

        if assessment["risk_level"] not in SIGNAL_LEVELS:
            continue

        events.extend(
            create_fraud_signal(
                assessment,
                decision,
                delay=sample_delay(
                    transaction_id, "fraud_analysis", seed, timing
                ),
            )
        )

    return events
