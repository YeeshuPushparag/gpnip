"""Summary of one payment's lifecycle, shared by follow-on transactions.

Refunds, reversals and (later) disputes all start from the original payment.
This module validates the original payment's events once and reports the
facts they need: amounts, currency, correlation and key timestamps.
"""
from datetime import datetime
from decimal import Decimal

from simulation.transactions.common import (
    exponent_of,
    parse_amount,
    parse_timestamp,
    validate_currency,
)
from simulation.transactions.event_types import (
    AUTHORIZATION_TYPES,
    PAYMENT_LIFECYCLE_TYPES,
)


def summarize_payment(events) -> dict:
    """
    Validate one approved payment's events and summarise them.

    The payment must be a single approved authorization, optionally followed by
    captures and later stages. Captures are optional: an authorization that was
    never captured is a valid input (it can still be reversed).

    Returns a dict with:
        transaction_id, correlation_id, authorization_id, currency, exponent,
        authorized (Decimal), captured (Decimal),
        authorization_timestamp, first_capture_timestamp,
        last_capture_timestamp (both None without captures), last_timestamp.
    """
    if not isinstance(events, list) or not events:
        raise ValueError("original_events must be a non-empty list.")

    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Every original event must be an event object.")

        if event.get("event_type") not in PAYMENT_LIFECYCLE_TYPES:
            raise ValueError(
                "original_events must be payment lifecycle events."
            )

        if not isinstance(event.get("payload"), dict):
            raise ValueError("Every original event needs an object payload.")

    transaction_ids = {e.get("transaction_id") for e in events}
    correlation_ids = {e.get("correlation_id") for e in events}

    if len(transaction_ids) != 1 or None in transaction_ids:
        raise ValueError(
            "All original events must belong to the same transaction."
        )

    if len(correlation_ids) != 1 or None in correlation_ids:
        raise ValueError(
            "All original events must share the same correlation_id."
        )

    authorizations = [
        e for e in events if e["event_type"] in AUTHORIZATION_TYPES
    ]

    if len(authorizations) != 1:
        raise ValueError(
            "Original transaction must have exactly one authorization."
        )

    authorization = authorizations[0]

    if authorization["event_type"] != "AUTHORIZATION_APPROVED":
        raise ValueError(
            "Only approved transactions can be refunded or reversed."
        )

    auth_payload = authorization["payload"]
    authorization_id = auth_payload.get("authorization_id")
    currency = validate_currency(
        auth_payload.get("currency_code"), "currency_code"
    )
    authorized = parse_amount(
        auth_payload.get("requested_amount"), "requested_amount"
    )
    exponent = exponent_of(auth_payload.get("requested_amount"))

    captured = Decimal("0")
    capture_timestamps: list[datetime] = []

    for capture in (e for e in events if e["event_type"] == "CAPTURE_COMPLETED"):
        payload = capture["payload"]

        if payload.get("authorization_id") != authorization_id:
            raise ValueError("Capture references the wrong authorization.")

        if payload.get("currency_code") != currency:
            raise ValueError(
                "Capture and authorization currencies do not match."
            )

        captured += parse_amount(
            payload.get("capture_amount"), "capture_amount"
        )
        capture_timestamps.append(
            parse_timestamp(capture.get("event_timestamp"), "event_timestamp")
        )

    if captured > authorized:
        raise ValueError(
            "Total captured amount exceeds the authorized amount."
        )

    return {
        "transaction_id": next(iter(transaction_ids)),
        "correlation_id": next(iter(correlation_ids)),
        "authorization_id": authorization_id,
        "currency": currency,
        "exponent": exponent,
        "authorized": authorized,
        "captured": captured,
        "authorization_timestamp": parse_timestamp(
            authorization.get("event_timestamp"), "event_timestamp"
        ),
        "first_capture_timestamp": (
            min(capture_timestamps) if capture_timestamps else None
        ),
        "last_capture_timestamp": (
            max(capture_timestamps) if capture_timestamps else None
        ),
        "last_timestamp": max(
            parse_timestamp(e.get("event_timestamp"), "event_timestamp")
            for e in events
        ),
    }
