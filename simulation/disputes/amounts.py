"""Amounts held by disputes.

Kept apart from the dispute engine so the refund engine can ask how much of a
payment is tied up in disputes without importing the dispute engine (which
itself imports the refund engine).
"""
from decimal import Decimal

from simulation.disputes.states import INACTIVE_STATUSES
from simulation.transactions.common import parse_amount
from simulation.transactions.event_types import DISPUTE_TYPES


def active_disputed_amount(
    dispute_events: list[dict] | None,
    transaction_id: str,
    currency_code: str,
) -> Decimal:
    """
    Total amount held by disputes against one payment.

    A dispute holds its amount until it ends in the merchant's favour
    (withdrawn, or chargeback reversed). Each dispute counts once, however
    many of its events are supplied, according to its latest event.
    """
    if not dispute_events:
        return Decimal("0")

    if not isinstance(dispute_events, list):
        raise ValueError("dispute_events must be a list.")

    latest: dict[str, dict] = {}
    amounts: dict[str, Decimal] = {}

    for event in dispute_events:
        if (
            not isinstance(event, dict)
            or event.get("event_type") not in DISPUTE_TYPES
        ):
            raise ValueError("Only dispute events can be supplied.")

        payload = event.get("payload")

        if not isinstance(payload, dict):
            raise ValueError("Dispute payload must be an object.")

        if payload.get("original_transaction_id") != transaction_id:
            raise ValueError("Dispute belongs to another transaction.")

        if payload.get("currency_code") != currency_code:
            raise ValueError("Dispute currency does not match.")

        dispute_id = payload.get("dispute_id")
        amount = parse_amount(payload.get("disputed_amount"), "disputed_amount")

        if amounts.setdefault(dispute_id, amount) != amount:
            raise ValueError(
                f"Dispute {dispute_id} amount changed between events."
            )

        current = latest.get(dispute_id)

        if current is None or event.get("event_sequence", 0) > current.get(
            "event_sequence", 0
        ):
            latest[dispute_id] = event

    return sum(
        (
            amounts[dispute_id]
            for dispute_id, event in latest.items()
            if event["payload"].get("dispute_status") not in INACTIVE_STATUSES
        ),
        Decimal("0"),
    )
