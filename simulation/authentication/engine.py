"""Risk-based authentication engine.

``decide_authentication`` chooses FRICTIONLESS, CHALLENGE or DECLINE for one
transaction from its fraud assessment. ``create_authentication_events`` turns a
CHALLENGE decision into the pre-authorization events:

    AUTHENTICATION_CHALLENGE_REQUESTED (sequence 1)
        -> AUTHENTICATION_SUCCEEDED | AUTHENTICATION_FAILED
           | AUTHENTICATION_EXPIRED (sequence 2)

They share the payment's ``transaction_id`` and ``correlation_id`` and precede
the authorization decision. Only a CHALLENGE produces events: a frictionless
payment has no authentication step, and a DECLINE is carried out by the
authorization decision (a later step). A successful challenge does not
guarantee approval; authorization remains a separate decision.
"""
import random
from datetime import timedelta
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

from simulation.authentication.config import (
    CARD_PRESENT_CHANNELS,
    DEFAULT_AUTH_CONFIG,
    AuthenticationConfig,
)
from simulation.transactions.common import parse_timestamp, validate_delay
from simulation.transactions.event_types import (
    AUTHORIZATION_TYPES,
    PRE_AUTHORIZATION_TYPES,
    VALID_AUTHENTICATION_SEQUENCES,
)

AUTHENTICATION_SCHEMA_VERSION = "1.1"
AUTHENTICATION_SOURCE_SYSTEM = "authentication_service"

STATUS_BY_EVENT_TYPE = {
    "AUTHENTICATION_CHALLENGE_REQUESTED": "PENDING",
    "AUTHENTICATION_SUCCEEDED": "SUCCEEDED",
    "AUTHENTICATION_FAILED": "FAILED",
    "AUTHENTICATION_EXPIRED": "EXPIRED",
}

_OUTCOME_EVENT = {
    "SUCCEEDED": "AUTHENTICATION_SUCCEEDED",
    "FAILED": "AUTHENTICATION_FAILED",
    "EXPIRED": "AUTHENTICATION_EXPIRED",
}

_ONE_MILLISECOND = timedelta(milliseconds=1)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _exemption(transaction: dict, config: AuthenticationConfig):
    """Return the exemption that applies to this transaction, or None."""
    if (
        config.exempt_card_present
        and transaction.get("channel") in CARD_PRESENT_CHANNELS
    ):
        return "CARD_PRESENT"

    limit = config.low_value_exemption_major

    if limit > 0:
        amount_minor = transaction["amount_minor"]
        exponent = transaction["currency_exponent"]

        if Decimal(amount_minor).scaleb(-exponent) <= limit:
            return "LOW_VALUE"

    return None


def _validate_transaction(transaction) -> None:
    if not isinstance(transaction, dict):
        raise ValueError("transaction must be an object.")

    required = {
        "transaction_id",
        "amount_minor",
        "currency_exponent",
        "transaction_timestamp",
    }
    missing = required - transaction.keys()

    if missing:
        raise ValueError(f"Transaction is missing fields: {sorted(missing)}")

    if not isinstance(transaction["transaction_id"], str) or not (
        transaction["transaction_id"]
    ):
        raise ValueError("transaction_id must be a non-empty string.")

    if not _is_int(transaction["amount_minor"]) or (
        transaction["amount_minor"] <= 0
    ):
        raise ValueError("amount_minor must be a positive integer.")

    exponent = transaction["currency_exponent"]

    if not _is_int(exponent) or not 0 <= exponent <= 6:
        raise ValueError("currency_exponent must be an integer from 0 to 6.")


def _validate_assessment(assessment, transaction_id: str) -> None:
    if not isinstance(assessment, dict):
        raise ValueError("assessment must be an object.")

    if assessment.get("transaction_id") != transaction_id:
        raise ValueError(
            "Assessment and transaction belong to different transactions."
        )

    score = assessment.get("risk_score")

    if not _is_int(score) or not 0 <= score <= 100:
        raise ValueError("risk_score must be an integer from 0 to 100.")

    if assessment.get("risk_level") not in ("LOW", "MEDIUM", "HIGH"):
        raise ValueError("risk_level must be LOW, MEDIUM or HIGH.")


def _sample_challenge(transaction_id: str, seed: int, config) -> tuple[str, str]:
    """Pick a challenge method and its outcome, reproducibly."""
    rng = random.Random(f"{seed}:{transaction_id}:authentication-challenge")

    methods = [method for method, _ in config.method_weights]
    weights = [weight for _, weight in config.method_weights]
    method = rng.choices(methods, weights=weights, k=1)[0]

    draw = rng.random()

    if draw < config.success_probability:
        outcome = "SUCCEEDED"
    elif draw < config.success_probability + config.failure_probability:
        outcome = "FAILED"
    else:
        outcome = "EXPIRED"

    return method, outcome


def decide_authentication(
    transaction: dict,
    assessment: dict,
    seed: int = 0,
    config: AuthenticationConfig = DEFAULT_AUTH_CONFIG,
) -> dict:
    """
    Decide how much friction one transaction meets.

    Returns a decision with: transaction_id, action (FRICTIONLESS | CHALLENGE |
    DECLINE), reason, exemption (or None), risk_score, risk_level and, for a
    CHALLENGE only, challenge_method and challenge_outcome.

    Reasons: HIGH_RISK, RISK_CHALLENGE, SAMPLED_CHALLENGE, EXEMPT_CARD_PRESENT,
    EXEMPT_LOW_VALUE, LOW_RISK.
    """
    if not isinstance(config, AuthenticationConfig):
        raise ValueError("config must be an AuthenticationConfig.")

    _validate_transaction(transaction)

    transaction_id = transaction["transaction_id"]
    _validate_assessment(assessment, transaction_id)

    score = assessment["risk_score"]
    exemption = _exemption(transaction, config)

    if score >= config.decline_threshold:
        # A high-risk payment is never exempt.
        action, reason, exemption = "DECLINE", "HIGH_RISK", None
    elif score >= config.challenge_threshold:
        if exemption:
            action, reason = "FRICTIONLESS", f"EXEMPT_{exemption}"
        else:
            action, reason = "CHALLENGE", "RISK_CHALLENGE"
    else:
        sampled = (
            exemption is None
            and random.Random(
                f"{seed}:{transaction_id}:authentication-sample"
            ).random()
            < config.low_risk_challenge_rate
        )

        if sampled:
            action, reason = "CHALLENGE", "SAMPLED_CHALLENGE"
        else:
            action, reason, exemption = "FRICTIONLESS", "LOW_RISK", None

    decision = {
        "transaction_id": transaction_id,
        "action": action,
        "reason": reason,
        "exemption": exemption,
        "risk_score": score,
        "risk_level": assessment["risk_level"],
        "challenge_method": None,
        "challenge_outcome": None,
    }

    if action == "CHALLENGE":
        method, outcome = _sample_challenge(transaction_id, seed, config)
        decision["challenge_method"] = method
        decision["challenge_outcome"] = outcome

    return decision


def _event(
    transaction_id: str,
    sequence: int,
    event_type: str,
    timestamp,
    decision: dict,
) -> dict:
    authentication_id = f"authn-{transaction_id}"

    return {
        "event_id": str(
            uuid5(
                NAMESPACE_URL,
                f"gpnip:authentication:{authentication_id}:{sequence}",
            )
        ),
        "transaction_id": transaction_id,
        "correlation_id": f"corr-{transaction_id}",
        "event_type": event_type,
        "event_timestamp": timestamp.isoformat(timespec="microseconds"),
        "event_sequence": sequence,
        "schema_version": AUTHENTICATION_SCHEMA_VERSION,
        "source_system": AUTHENTICATION_SOURCE_SYSTEM,
        "payload": {
            "authentication_id": authentication_id,
            "challenge_method": decision["challenge_method"],
            "authentication_status": STATUS_BY_EVENT_TYPE[event_type],
            "risk_score": decision["risk_score"],
            "risk_level": decision["risk_level"],
        },
    }


def create_authentication_events(
    transaction: dict,
    decision: dict,
    delay: timedelta = timedelta(0),
    config: AuthenticationConfig = DEFAULT_AUTH_CONFIG,
) -> list[dict]:
    """
    Create the challenge request and its outcome for a CHALLENGE decision.

    delay:
        How long the cardholder took to answer. An EXPIRED challenge ignores
        it and lasts ``config.challenge_timeout`` instead.

    Returns the two events, ready to pass to ``authorize_transaction`` as
    ``pre_authorization_events``.
    """
    validate_delay(delay, "delay")
    _validate_transaction(transaction)

    if not isinstance(decision, dict) or decision.get("action") != "CHALLENGE":
        raise ValueError("Only a CHALLENGE decision produces events.")

    if decision.get("transaction_id") != transaction["transaction_id"]:
        raise ValueError(
            "Decision and transaction belong to different transactions."
        )

    outcome = decision.get("challenge_outcome")

    if outcome not in _OUTCOME_EVENT:
        raise ValueError("challenge_outcome must be SUCCEEDED, FAILED or EXPIRED.")

    if not decision.get("challenge_method"):
        raise ValueError("A challenge needs a challenge_method.")

    transaction_id = transaction["transaction_id"]

    requested_at = (
        parse_timestamp(
            transaction["transaction_timestamp"], "transaction_timestamp"
        )
        + _ONE_MILLISECOND
    )

    answered_in = (
        config.challenge_timeout if outcome == "EXPIRED" else delay
    )

    return [
        _event(
            transaction_id, 1, "AUTHENTICATION_CHALLENGE_REQUESTED",
            requested_at, decision,
        ),
        _event(
            transaction_id, 2, _OUTCOME_EVENT[outcome],
            requested_at + answered_in + _ONE_MILLISECOND, decision,
        ),
    ]


def reconcile_authentication(
    authentication_events: list[dict],
    authorization_event: dict | None = None,
) -> dict:
    """
    Check a challenge's events, and optionally their place before the
    authorization decision.

    Verifies the request-then-outcome shape, shared identity, a consistent
    method and risk, statuses that match event types, and increasing
    timestamps. With ``authorization_event`` it also checks that the decision
    belongs to the same payment and follows the challenge.
    """
    if not isinstance(authentication_events, list) or not (
        authentication_events
    ):
        raise ValueError("authentication_events must be a non-empty list.")

    for event in authentication_events:
        if (
            not isinstance(event, dict)
            or event.get("event_type") not in PRE_AUTHORIZATION_TYPES
        ):
            raise ValueError("Only authentication events can be reconciled.")

    ordered = sorted(
        authentication_events, key=lambda event: event["event_sequence"]
    )

    event_types = [event["event_type"] for event in ordered]

    if event_types not in VALID_AUTHENTICATION_SEQUENCES:
        raise ValueError(f"Invalid authentication sequence: {event_types}")

    if [event["event_sequence"] for event in ordered] != [1, 2]:
        raise ValueError("Authentication events must have sequences 1 and 2.")

    first, last = ordered

    for field in ("transaction_id", "correlation_id"):
        if first.get(field) != last.get(field):
            raise ValueError(f"Authentication events disagree on {field}.")

    payloads = [event.get("payload") for event in ordered]

    if not all(isinstance(p, dict) for p in payloads):
        raise ValueError("Authentication events need object payloads.")

    for field in (
        "authentication_id", "challenge_method", "risk_score", "risk_level"
    ):
        if payloads[0].get(field) != payloads[1].get(field):
            raise ValueError(f"Authentication events disagree on {field}.")

    for event, payload in zip(ordered, payloads):
        if payload.get("authentication_status") != STATUS_BY_EVENT_TYPE[
            event["event_type"]
        ]:
            raise ValueError(
                "authentication_status does not match the event type."
            )

    requested_at = parse_timestamp(first["event_timestamp"], "event_timestamp")
    answered_at = parse_timestamp(last["event_timestamp"], "event_timestamp")

    if answered_at <= requested_at:
        raise ValueError("The outcome must follow the challenge request.")

    if authorization_event is not None:
        if (
            not isinstance(authorization_event, dict)
            or authorization_event.get("event_type") not in AUTHORIZATION_TYPES
        ):
            raise ValueError(
                "authorization_event must be an authorization decision."
            )

        if authorization_event.get("transaction_id") != first["transaction_id"]:
            raise ValueError(
                "Authentication and authorization belong to different "
                "transactions."
            )

        if authorization_event.get("event_sequence") != 3:
            raise ValueError(
                "The authorization decision must follow the challenge "
                "(sequence 3)."
            )

        if parse_timestamp(
            authorization_event["event_timestamp"], "event_timestamp"
        ) <= answered_at:
            raise ValueError(
                "The authorization decision must follow the challenge outcome."
            )

    return {
        "transaction_id": first["transaction_id"],
        "authentication_id": payloads[0]["authentication_id"],
        "challenge_method": payloads[0]["challenge_method"],
        "outcome": payloads[1]["authentication_status"],
        "duration_seconds": (answered_at - requested_at).total_seconds(),
        "reconciled": True,
    }
