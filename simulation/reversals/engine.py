"""Reversal engine.

A reversal releases the part of an authorization that was never captured, for
example when an order is cancelled or only partly fulfilled. It is not a refund:
a refund returns money from a payment that was already captured.

Like a refund, a reversal is its own transaction. It has its own
``transaction_id``, shares the original payment's ``correlation_id`` and points
back to the original through ``original_transaction_id``:

    REVERSAL_REQUESTED (sequence 1) -> REVERSAL_COMPLETED (sequence 2)

Rules:

* The original must be an approved authorization. Captures are optional.
* Captured plus reversed amounts in aggregate cannot exceed the authorized
  amount. Requested and completed reversals both hold their amount.
* A reversal must follow the authorization.
* Capture respects reversals: pass a payment's reversal events to
  ``capture_transaction`` so released amount can no longer be captured.
"""
from datetime import timedelta
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

from simulation.transactions.common import (
    format_amount,
    parse_amount,
    parse_timestamp,
    validate_delay,
)
from simulation.transactions.event_types import REVERSAL_TYPES
from simulation.transactions.payment_summary import summarize_payment

REVERSAL_SCHEMA_VERSION = "1.1"
REVERSAL_SOURCE_SYSTEM = "reversal_service"

REVERSAL_REASONS = frozenset({
    "CUSTOMER_CANCELLED",
    "MERCHANT_CANCELLED",
    "ORDER_PARTIALLY_FULFILLED",
    "PROCESSING_ERROR",
    "TIMEOUT",
})

_STATUS_BY_TYPE = {
    "REVERSAL_REQUESTED": "REQUESTED",
    "REVERSAL_COMPLETED": "COMPLETED",
}

_ONE_MILLISECOND = timedelta(milliseconds=1)


def _group_reversals(reversal_events, original: dict):
    """
    Validate reversal events against the original payment and group them.

    Returns ({reversal_id: group}, latest_event_timestamp). Each group holds the
    reversal's transaction_id, amount, status (PENDING or COMPLETED) and its
    ordered events.
    """
    if reversal_events is None:
        reversal_events = []

    if not isinstance(reversal_events, list):
        raise ValueError("reversal events must be a list.")

    by_reversal_id: dict[str, list[dict]] = {}

    for event in reversal_events:
        if not isinstance(event, dict):
            raise ValueError("Every reversal event must be an event object.")

        if event.get("event_type") not in REVERSAL_TYPES:
            raise ValueError(
                "Only reversal events can be supplied as reversals."
            )

        payload = event.get("payload")

        if not isinstance(payload, dict):
            raise ValueError("Every reversal event needs an object payload.")

        if payload.get("original_transaction_id") != original["transaction_id"]:
            raise ValueError(
                "Reversal references a different original transaction."
            )

        if event.get("correlation_id") != original["correlation_id"]:
            raise ValueError(
                "Reversal must share the original correlation_id."
            )

        if payload.get("authorization_id") != original["authorization_id"]:
            raise ValueError(
                "Reversal references a different authorization."
            )

        reversal_id = payload.get("reversal_id")

        if not isinstance(reversal_id, str) or not reversal_id:
            raise ValueError("Reversal event has an invalid reversal_id.")

        by_reversal_id.setdefault(reversal_id, []).append(event)

    groups = {}
    transaction_ids_seen = {}
    latest = None

    for reversal_id, events in by_reversal_id.items():
        events = sorted(events, key=lambda e: e.get("event_sequence", 0))

        transaction_ids = {e.get("transaction_id") for e in events}

        if len(transaction_ids) != 1 or None in transaction_ids:
            raise ValueError(
                f"Reversal {reversal_id} must belong to exactly one "
                "transaction."
            )

        transaction_id = next(iter(transaction_ids))

        if transaction_id in transaction_ids_seen:
            raise ValueError(
                f"Transaction {transaction_id} carries more than one reversal."
            )

        if transaction_id == original["transaction_id"]:
            raise ValueError("A reversal needs its own transaction_id.")

        transaction_ids_seen[transaction_id] = reversal_id

        types = [e["event_type"] for e in events]

        if types not in (
            ["REVERSAL_REQUESTED"],
            ["REVERSAL_REQUESTED", "REVERSAL_COMPLETED"],
        ):
            raise ValueError(
                f"Invalid reversal lifecycle for reversal {reversal_id}."
            )

        if [e.get("event_sequence") for e in events] != list(
            range(1, len(events) + 1)
        ):
            raise ValueError(
                f"Reversal {reversal_id} event sequences must start at 1 "
                "and be contiguous."
            )

        amounts = set()
        timestamps = []

        for event in events:
            payload = event["payload"]

            if payload.get("reversal_status") != _STATUS_BY_TYPE[
                event["event_type"]
            ]:
                raise ValueError(
                    f"Reversal status does not match event type "
                    f"for reversal {reversal_id}."
                )

            if payload.get("currency_code") != original["currency"]:
                raise ValueError(
                    "Currencies do not reconcile across reversal and payment."
                )

            if payload.get("reversal_reason") not in REVERSAL_REASONS:
                raise ValueError(
                    f"Reversal {reversal_id} needs a valid reversal_reason."
                )

            amounts.add(
                parse_amount(payload.get("reversal_amount"), "reversal_amount")
            )
            timestamps.append(
                parse_timestamp(
                    event.get("event_timestamp"), "event_timestamp"
                )
            )

        if len(amounts) != 1:
            raise ValueError(
                f"Reversal {reversal_id} amount changed between events."
            )

        if any(b <= a for a, b in zip(timestamps, timestamps[1:])):
            raise ValueError(
                f"Reversal {reversal_id} event timestamps must strictly "
                "increase."
            )

        if timestamps[0] <= original["authorization_timestamp"]:
            raise ValueError(
                "A reversal cannot precede the original authorization."
            )

        groups[reversal_id] = {
            "transaction_id": transaction_id,
            "amount": next(iter(amounts)),
            "status": (
                "COMPLETED"
                if types[-1] == "REVERSAL_COMPLETED"
                else "PENDING"
            ),
            "events": events,
        }

        group_latest = max(timestamps)
        latest = group_latest if latest is None else max(latest, group_latest)

    return groups, latest


def _held_by_reversals(groups: dict) -> Decimal:
    """Amount held by reversals that are requested or completed."""
    return sum((g["amount"] for g in groups.values()), Decimal("0"))


def reversed_amount_for_authorization(
    reversal_events: list[dict] | None,
    transaction_id: str,
    authorization_id: str,
    currency_code: str,
) -> Decimal:
    """
    Total amount held by reversals against one authorization.

    Each reversal counts once, however many of its events are supplied. Used by
    the capture engine so released amount cannot be captured.
    """
    if not reversal_events:
        return Decimal("0")

    if not isinstance(reversal_events, list):
        raise ValueError("reversal_events must be a list.")

    amount_by_reversal: dict[str, Decimal] = {}

    for event in reversal_events:
        if (
            not isinstance(event, dict)
            or event.get("event_type") not in REVERSAL_TYPES
        ):
            raise ValueError("Only reversal events can be supplied.")

        payload = event.get("payload")

        if not isinstance(payload, dict):
            raise ValueError("Reversal payload must be an object.")

        if payload.get("original_transaction_id") != transaction_id:
            raise ValueError("Reversal belongs to another transaction.")

        if payload.get("authorization_id") != authorization_id:
            raise ValueError("Reversal references another authorization.")

        if payload.get("currency_code") != currency_code:
            raise ValueError("Reversal currency does not match.")

        amount = parse_amount(payload.get("reversal_amount"), "reversal_amount")
        reversal_id = payload.get("reversal_id")

        if amount_by_reversal.setdefault(reversal_id, amount) != amount:
            raise ValueError(
                f"Reversal {reversal_id} amount changed between events."
            )

    return sum(amount_by_reversal.values(), Decimal("0"))


def get_reversible_amount_minor(
    original_events: list[dict],
    previous_reversal_events: list[dict] | None = None,
) -> int:
    """Return the authorized amount (minor units) not captured or reversed."""
    original = summarize_payment(original_events)
    groups, _ = _group_reversals(previous_reversal_events, original)

    remaining = (
        original["authorized"]
        - original["captured"]
        - _held_by_reversals(groups)
    )

    if remaining <= 0:
        return 0

    return int(remaining.scaleb(original["exponent"]))


def create_reversal(
    original_events: list[dict],
    reversal_amount_minor: int | None = None,
    previous_reversal_events: list[dict] | None = None,
    reason: str = "CUSTOMER_CANCELLED",
    delay: timedelta = timedelta(0),
    processing_delay: timedelta = timedelta(0),
) -> list[dict]:
    """
    Create one reversal as two events: REVERSAL_REQUESTED, REVERSAL_COMPLETED.

    original_events:
        The payment's lifecycle events (authorization and any captures).
    reversal_amount_minor:
        Amount to release, in minor units. Defaults to everything that is
        neither captured nor already reversed.
    previous_reversal_events:
        Events of reversals already made against this payment.
    reason:
        Why the authorization is being released.
    delay:
        Time between the latest earlier event (last capture or authorization,
        or a previous reversal) and this reversal request.
    processing_delay:
        Time between the request and its completion.

    The same inputs always produce the same events.
    """
    validate_delay(delay, "delay")
    validate_delay(processing_delay, "processing_delay")

    if reason not in REVERSAL_REASONS:
        raise ValueError(
            f"reason must be one of {sorted(REVERSAL_REASONS)}."
        )

    original = summarize_payment(original_events)
    groups, latest_reversal_timestamp = _group_reversals(
        previous_reversal_events, original
    )

    exponent = original["exponent"]
    remaining = (
        original["authorized"]
        - original["captured"]
        - _held_by_reversals(groups)
    )

    if remaining <= 0:
        raise ValueError(
            "Authorization has no reversible amount remaining."
        )

    remaining_minor = int(remaining.scaleb(exponent))

    if reversal_amount_minor is None:
        reversal_amount_minor = remaining_minor

    if (
        isinstance(reversal_amount_minor, bool)
        or not isinstance(reversal_amount_minor, int)
        or reversal_amount_minor <= 0
    ):
        raise ValueError("reversal_amount_minor must be a positive integer.")

    if reversal_amount_minor > remaining_minor:
        raise ValueError("Reversal amount exceeds the reversible amount.")

    reversal_number = len(groups) + 1
    original_id = original["transaction_id"]
    reversal_id = f"rev-{original_id}-{reversal_number:03d}"
    reversal_transaction_id = f"reversal-{original_id}-{reversal_number:03d}"

    if reversal_id in groups:
        raise ValueError("Reversal identifier already exists.")

    base = original["last_capture_timestamp"] or original[
        "authorization_timestamp"
    ]

    if latest_reversal_timestamp is not None:
        base = max(base, latest_reversal_timestamp)

    requested_at = base + delay + _ONE_MILLISECOND
    completed_at = requested_at + processing_delay + _ONE_MILLISECOND

    amount_text = format_amount(
        Decimal(reversal_amount_minor).scaleb(-exponent), exponent
    )

    def build(sequence: int, event_type: str, timestamp) -> dict:
        return {
            "event_id": str(
                uuid5(
                    NAMESPACE_URL,
                    f"gpnip:reversal:{reversal_id}:{event_type}",
                )
            ),
            "transaction_id": reversal_transaction_id,
            "correlation_id": original["correlation_id"],
            "event_type": event_type,
            "event_timestamp": timestamp.isoformat(timespec="microseconds"),
            "event_sequence": sequence,
            "schema_version": REVERSAL_SCHEMA_VERSION,
            "source_system": REVERSAL_SOURCE_SYSTEM,
            "payload": {
                "reversal_id": reversal_id,
                "original_transaction_id": original_id,
                "authorization_id": original["authorization_id"],
                "reversal_amount": amount_text,
                "currency_code": original["currency"],
                "reversal_status": _STATUS_BY_TYPE[event_type],
                "reversal_reason": reason,
            },
        }

    return [
        build(1, "REVERSAL_REQUESTED", requested_at),
        build(2, "REVERSAL_COMPLETED", completed_at),
    ]


def reconcile_reversals(
    original_events: list[dict],
    reversal_events: list[dict],
) -> dict:
    """
    Reconcile all reversals against their original payment.

    Checks that every reversal references the original transaction and
    authorization, shares its correlation_id and currency, follows a valid
    reversal lifecycle, does not precede the authorization, and that captured
    plus reversed amounts do not exceed the authorized amount.

    Works for payments that were never captured, which
    ``reconcile_payment_lifecycle`` does not cover.
    """
    if not isinstance(reversal_events, list) or not reversal_events:
        raise ValueError("reversal_events must be a non-empty list.")

    original = summarize_payment(original_events)
    groups, _ = _group_reversals(reversal_events, original)

    exponent = original["exponent"]
    authorized = original["authorized"]
    captured = original["captured"]
    held = _held_by_reversals(groups)

    if captured + held > authorized:
        raise ValueError(
            "Captured and reversed amounts exceed the authorized amount."
        )

    completed = sum(
        (g["amount"] for g in groups.values() if g["status"] == "COMPLETED"),
        Decimal("0"),
    )
    pending = held - completed
    remaining = authorized - captured - held

    return {
        "original_transaction_id": original["transaction_id"],
        "correlation_id": original["correlation_id"],
        "currency": original["currency"],
        "authorized_amount": format_amount(authorized, exponent),
        "captured_amount": format_amount(captured, exponent),
        "reversed_amount": format_amount(completed, exponent),
        "pending_amount": format_amount(pending, exponent),
        "remaining_amount": format_amount(remaining, exponent),
        "reversal_count": sum(
            1 for g in groups.values() if g["status"] == "COMPLETED"
        ),
        "fully_reversed": captured == 0 and completed == authorized,
        "authorization_closed": remaining == 0 and pending == 0,
        "reconciled": True,
    }
