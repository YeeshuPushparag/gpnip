
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Mapping
from uuid import NAMESPACE_URL, uuid5

from simulation.authorization.policies import (
    ISSUER_POLICIES,
    IssuerPolicy,
)
from simulation.transactions.event_types import PRE_AUTHORIZATION_TYPES


SUPPORTED_CURRENCIES = {
    "USD",
    "GBP",
    "SGD",
    "EUR",
    "INR",
}


DECLINE_RESPONSES = {
    "INVALID_TRANSACTION": "12",
    "INVALID_AMOUNT": "13",
    "TRANSACTION_NOT_PERMITTED": "57",
    "EXCEEDS_WITHDRAWAL_LIMIT": "61",
    "RESTRICTED_CARD": "62",
    # Authentication outcomes (see ADR 0009).
    "SUSPECTED_FRAUD": "59",
    "AUTHENTICATION_FAILED": "05",
    "AUTHENTICATION_EXPIRED": "05",
}

_AUTHENTICATION_DECLINES = {
    "AUTHENTICATION_FAILED": "AUTHENTICATION_FAILED",
    "AUTHENTICATION_EXPIRED": "AUTHENTICATION_EXPIRED",
}


def _format_amount(amount_minor: int, exponent: int) -> str:
    amount = Decimal(amount_minor).scaleb(-exponent)
    return f"{amount:.{exponent}f}"


def _event_timestamp(transaction_timestamp: str) -> str:
    timestamp = datetime.fromisoformat(
        transaction_timestamp.replace("Z", "+00:00")
    )

    if timestamp.tzinfo is None:
        raise ValueError("Transaction timestamp must include a timezone.")

    return (timestamp + timedelta(milliseconds=1)).isoformat()


def _decline_reason(
    transaction: dict,
    policy: IssuerPolicy,
) -> tuple[str, str] | None:

    amount_minor = transaction["amount_minor"]

    if transaction["transaction_status"] != "PENDING_AUTHORIZATION":
        return "INVALID_TRANSACTION", DECLINE_RESPONSES["INVALID_TRANSACTION"]

    if amount_minor <= 0:
        return "INVALID_AMOUNT", DECLINE_RESPONSES["INVALID_AMOUNT"]

    if transaction["currency_code"] not in SUPPORTED_CURRENCIES:
        return (
            "TRANSACTION_NOT_PERMITTED",
            DECLINE_RESPONSES["TRANSACTION_NOT_PERMITTED"],
        )

    if amount_minor > policy.max_transaction_amount_minor:
        return (
            "EXCEEDS_WITHDRAWAL_LIMIT",
            DECLINE_RESPONSES["EXCEEDS_WITHDRAWAL_LIMIT"],
        )

    if (
        transaction["is_cross_border"]
        and not policy.allow_cross_border
    ):
        return (
            "RESTRICTED_CARD",
            DECLINE_RESPONSES["RESTRICTED_CARD"],
        )

    return None


def _sequence_after_pre_authorization(
    transaction_id: str,
    pre_authorization_events: list[dict] | None,
    transaction_timestamp: str,
) -> tuple[int, str]:
    """
    Return (event_sequence, event_timestamp) for the authorization decision.

    Without pre-authorization events the decision is sequence 1, one
    millisecond after the transaction. With them (for example an
    authentication challenge) it follows the last of those events.
    """
    if not pre_authorization_events:
        return 1, _event_timestamp(transaction_timestamp)

    if not isinstance(pre_authorization_events, list):
        raise ValueError("pre_authorization_events must be a list.")

    for event in pre_authorization_events:
        if not isinstance(event, dict):
            raise ValueError(
                "Every pre-authorization event must be an event object."
            )

        if event.get("transaction_id") != transaction_id:
            raise ValueError(
                "Pre-authorization event belongs to another transaction."
            )

        if event.get("event_type") not in PRE_AUTHORIZATION_TYPES:
            raise ValueError(
                "Only pre-authorization events can precede an authorization."
            )

    ordered = sorted(
        pre_authorization_events,
        key=lambda event: event["event_sequence"],
    )

    if [event["event_sequence"] for event in ordered] != list(
        range(1, len(ordered) + 1)
    ):
        raise ValueError(
            "Pre-authorization event sequences must start at 1 "
            "and be contiguous."
        )

    last = ordered[-1]

    return len(ordered) + 1, _event_timestamp(last["event_timestamp"])


def _authentication_decline(
    transaction_id: str,
    pre_authorization_events: list[dict] | None,
    authentication_decision: dict | None,
) -> tuple[str, str] | None:
    """
    Return a decline for the authentication result, or None.

    A failed or expired challenge, or a DECLINE authentication decision, stops
    the payment. A successful challenge or a frictionless decision does not
    approve it: the issuer rules still apply. The decision, when given, must
    agree with the challenge events.
    """
    events = pre_authorization_events or []
    event_types = [e.get("event_type") for e in events]
    outcome = next(
        (t for t in event_types if t in _AUTHENTICATION_DECLINES), None
    )
    succeeded = "AUTHENTICATION_SUCCEEDED" in event_types

    if authentication_decision is not None:
        if not isinstance(authentication_decision, dict):
            raise ValueError("authentication_decision must be an object.")

        if authentication_decision.get("transaction_id") != transaction_id:
            raise ValueError(
                "Authentication decision belongs to another transaction."
            )

        action = authentication_decision.get("action")

        if action not in ("FRICTIONLESS", "CHALLENGE", "DECLINE"):
            raise ValueError("Unknown authentication action.")

        if (action == "CHALLENGE") != bool(events):
            raise ValueError(
                "Authentication decision and challenge events disagree: a "
                "challenge needs events, and only a challenge has them."
            )

        if events:
            expected = authentication_decision.get("challenge_outcome")
            actual = (
                "SUCCEEDED" if succeeded else
                outcome.removeprefix("AUTHENTICATION_") if outcome else None
            )

            if expected != actual:
                raise ValueError(
                    "Authentication decision and challenge outcome disagree."
                )

        if action == "DECLINE":
            return "SUSPECTED_FRAUD", DECLINE_RESPONSES["SUSPECTED_FRAUD"]

    if outcome is not None:
        reason = _AUTHENTICATION_DECLINES[outcome]
        return reason, DECLINE_RESPONSES[reason]

    return None


def authorize_transaction(
    transaction: dict,
    issuer_policies: Mapping[str, IssuerPolicy] = ISSUER_POLICIES,
    pre_authorization_events: list[dict] | None = None,
    authentication_decision: dict | None = None,
) -> dict:

    required_fields = {
        "transaction_id",
        "issuer_id",
        "amount_minor",
        "currency_code",
        "currency_exponent",
        "is_cross_border",
        "transaction_status",
        "transaction_timestamp",
    }

    missing_fields = required_fields - transaction.keys()

    if missing_fields:
        raise ValueError(
            f"Transaction is missing fields: {sorted(missing_fields)}"
        )

    amount_minor = transaction["amount_minor"]
    exponent = transaction["currency_exponent"]

    if (
        isinstance(amount_minor, bool)
        or not isinstance(amount_minor, int)
    ):
        raise ValueError("amount_minor must be an integer.")

    if (
        isinstance(exponent, bool)
        or not isinstance(exponent, int)
        or exponent < 0
        or exponent > 6
    ):
        raise ValueError("currency_exponent must be an integer from 0 to 6.")

    if not isinstance(transaction["is_cross_border"], bool):
        raise ValueError("is_cross_border must be a boolean.")

    issuer_id = transaction["issuer_id"]
    policy = issuer_policies.get(issuer_id)

    if policy is None:
        raise ValueError(f"No authorization policy for issuer: {issuer_id}")

    decline = _decline_reason(transaction, policy)

    if decline is None:
        decline = _authentication_decline(
            transaction["transaction_id"],
            pre_authorization_events,
            authentication_decision,
        )

    if decline is None:
        status = "APPROVED"
        response_code = "00"
        event_type = "AUTHORIZATION_APPROVED"
    else:
        _, response_code = decline
        status = "DECLINED"
        event_type = "AUTHORIZATION_DECLINED"

    transaction_id = transaction["transaction_id"]

    authorization_id = f"auth-{transaction_id}"
    correlation_id = f"corr-{transaction_id}"

    event_id = str(
        uuid5(
            NAMESPACE_URL,
            f"gpnip:authorization:{transaction_id}",
        )
    )

    event_sequence, event_timestamp = _sequence_after_pre_authorization(
        transaction_id,
        pre_authorization_events,
        transaction["transaction_timestamp"],
    )

    return {
        "event_id": event_id,
        "transaction_id": transaction_id,
        "correlation_id": correlation_id,
        "event_type": event_type,
        "event_timestamp": event_timestamp,
        "event_sequence": event_sequence,
        "schema_version": "1.0",
        "source_system": "payment_switch",
        "payload": {
            "authorization_id": authorization_id,
            "authorization_status": status,
            "requested_amount": _format_amount(
                amount_minor,
                exponent,
            ),
            "currency_code": transaction["currency_code"],
            "response_code": response_code,
            "issuer_id": issuer_id,
        },
    }


def authorize_transactions(
    transactions: list[dict],
    issuer_policies: Mapping[str, IssuerPolicy] = ISSUER_POLICIES,
    authentication_decisions: list[dict] | None = None,
    authentication_events: Mapping[str, list[dict]] | None = None,
) -> list[dict]:
    """
    Authorize every transaction.

    authentication_decisions / authentication_events:
        Output of ``generate_authentication``. When given, every transaction
        needs a decision, and challenged ones are authorized after their
        challenge events.
    """
    if authentication_decisions is None:
        if authentication_events:
            raise ValueError(
                "authentication_events need authentication_decisions."
            )

        return [
            authorize_transaction(transaction, issuer_policies)
            for transaction in transactions
        ]

    decisions = {d["transaction_id"]: d for d in authentication_decisions}
    events = authentication_events or {}

    results = []

    for transaction in transactions:
        decision = decisions.get(transaction["transaction_id"])

        if decision is None:
            raise ValueError(
                f"No authentication decision for "
                f"{transaction['transaction_id']}."
            )

        results.append(
            authorize_transaction(
                transaction,
                issuer_policies,
                pre_authorization_events=events.get(
                    transaction["transaction_id"]
                ),
                authentication_decision=decision,
            )
        )

    return results
