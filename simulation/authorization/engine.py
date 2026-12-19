
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Mapping
from uuid import NAMESPACE_URL, uuid5

from simulation.authorization.policies import (
    ISSUER_POLICIES,
    IssuerPolicy,
)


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


def authorize_transaction(
    transaction: dict,
    issuer_policies: Mapping[str, IssuerPolicy] = ISSUER_POLICIES,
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

    return {
        "event_id": event_id,
        "transaction_id": transaction_id,
        "correlation_id": correlation_id,
        "event_type": event_type,
        "event_timestamp": _event_timestamp(
            transaction["transaction_timestamp"]
        ),
        "event_sequence": 1,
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
) -> list[dict]:

    return [
        authorize_transaction(transaction, issuer_policies)
        for transaction in transactions
    ]
