"""Refund engine.

A refund is its own transaction. It has its own ``transaction_id``, shares the
original payment's ``correlation_id`` and points back to the original through
``original_transaction_id`` in its payload:

    REFUND_REQUESTED (sequence 1) -> REFUND_COMPLETED | REFUND_FAILED (sequence 2)

Eligibility rules (see docs/data-dictionary/transaction-lifecycle.md):

* The original transaction must be an approved authorization with at least one
  completed capture.
* Refunds in aggregate cannot exceed the captured amount. Refunds that are
  requested or completed count against that amount; failed refunds do not.
* A refund cannot precede the original capture.

A refund is not a reversal: a refund returns money from an already captured
payment, while a reversal releases an authorization.
"""
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid5

from simulation.transactions.event_types import (
    AUTHORIZATION_TYPES,
    PAYMENT_LIFECYCLE_TYPES,
    REFUND_TYPES,
)

REFUND_SCHEMA_VERSION = "1.1"
REFUND_SOURCE_SYSTEM = "refund_service"

FAILURE_REASONS = frozenset({
    "CARD_CLOSED",
    "ACCOUNT_BLOCKED",
    "ISSUER_UNAVAILABLE",
})

_STATUS_BY_TYPE = {
    "REFUND_REQUESTED": "REQUESTED",
    "REFUND_COMPLETED": "COMPLETED",
    "REFUND_FAILED": "FAILED",
}

_ONE_MILLISECOND = timedelta(milliseconds=1)


# --------------------------------------------------------------------------
# Parsing helpers
# --------------------------------------------------------------------------

def _parse_timestamp(value, field_name: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be an ISO 8601 string.")

    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(
            f"{field_name} must be a valid ISO 8601 timestamp."
        ) from exc

    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError(f"{field_name} must include a timezone.")

    return timestamp


def _parse_amount(value, field_name: str) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(
            f"{field_name} must be a valid decimal amount."
        ) from exc

    if not amount.is_finite() or amount <= 0:
        raise ValueError(f"{field_name} must be positive.")

    return amount


def _validate_currency(value, field_name: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 3
        or not value.isalpha()
        or value != value.upper()
    ):
        raise ValueError(f"{field_name} must be a valid currency code.")

    return value


def _exponent_of(amount_text: str) -> int:
    """Number of decimal places an amount string was formatted with."""
    exponent = Decimal(str(amount_text)).as_tuple().exponent
    return max(0, -int(exponent))


def _format_amount(amount: Decimal, exponent: int) -> str:
    return f"{amount:.{exponent}f}"


def _validate_delay(value, name: str) -> None:
    if not isinstance(value, timedelta):
        raise ValueError(f"{name} must be a timedelta.")

    if value < timedelta(0):
        raise ValueError(f"{name} cannot be negative.")


# --------------------------------------------------------------------------
# Original payment
# --------------------------------------------------------------------------

def _summarize_original(original_events) -> dict:
    """Validate the original payment's events and summarise what is refundable."""
    if not isinstance(original_events, list) or not original_events:
        raise ValueError("original_events must be a non-empty list.")

    for event in original_events:
        if not isinstance(event, dict):
            raise ValueError("Every original event must be an event object.")

        if event.get("event_type") not in PAYMENT_LIFECYCLE_TYPES:
            raise ValueError(
                "original_events must be payment lifecycle events."
            )

        if not isinstance(event.get("payload"), dict):
            raise ValueError("Every original event needs an object payload.")

    transaction_ids = {e.get("transaction_id") for e in original_events}
    correlation_ids = {e.get("correlation_id") for e in original_events}

    if len(transaction_ids) != 1 or None in transaction_ids:
        raise ValueError(
            "All original events must belong to the same transaction."
        )

    if len(correlation_ids) != 1 or None in correlation_ids:
        raise ValueError(
            "All original events must share the same correlation_id."
        )

    authorizations = [
        e for e in original_events
        if e["event_type"] in AUTHORIZATION_TYPES
    ]

    if len(authorizations) != 1:
        raise ValueError(
            "Original transaction must have exactly one authorization."
        )

    authorization = authorizations[0]

    if authorization["event_type"] != "AUTHORIZATION_APPROVED":
        raise ValueError("Only approved transactions can be refunded.")

    auth_payload = authorization["payload"]
    authorization_id = auth_payload.get("authorization_id")
    currency = _validate_currency(
        auth_payload.get("currency_code"), "currency_code"
    )
    exponent = _exponent_of(auth_payload.get("requested_amount"))

    captures = [
        e for e in original_events
        if e["event_type"] == "CAPTURE_COMPLETED"
    ]

    if not captures:
        raise ValueError(
            "Original transaction has no completed capture to refund."
        )

    captured = Decimal("0")
    capture_timestamps = []

    for capture in captures:
        payload = capture["payload"]

        if payload.get("authorization_id") != authorization_id:
            raise ValueError(
                "Capture references the wrong authorization."
            )

        if payload.get("currency_code") != currency:
            raise ValueError(
                "Capture and authorization currencies do not match."
            )

        captured += _parse_amount(
            payload.get("capture_amount"), "capture_amount"
        )
        capture_timestamps.append(
            _parse_timestamp(capture.get("event_timestamp"), "event_timestamp")
        )

    last_timestamp = max(
        _parse_timestamp(e.get("event_timestamp"), "event_timestamp")
        for e in original_events
    )

    return {
        "transaction_id": next(iter(transaction_ids)),
        "correlation_id": next(iter(correlation_ids)),
        "currency": currency,
        "exponent": exponent,
        "captured": captured,
        "first_capture_timestamp": min(capture_timestamps),
        "last_timestamp": last_timestamp,
    }


# --------------------------------------------------------------------------
# Existing refunds
# --------------------------------------------------------------------------

def _group_refunds(refund_events, original: dict) -> tuple[dict, datetime | None]:
    """
    Validate refund events against the original payment and group them.

    Returns ({refund_id: group}, latest_event_timestamp). Each group holds the
    refund's transaction_id, amount, status (PENDING, COMPLETED or FAILED) and
    its ordered events.
    """
    if refund_events is None:
        refund_events = []

    if not isinstance(refund_events, list):
        raise ValueError("refund events must be a list.")

    by_refund_id: dict[str, list[dict]] = {}

    for event in refund_events:
        if not isinstance(event, dict):
            raise ValueError("Every refund event must be an event object.")

        if event.get("event_type") not in REFUND_TYPES:
            raise ValueError("Only refund events can be supplied as refunds.")

        payload = event.get("payload")

        if not isinstance(payload, dict):
            raise ValueError("Every refund event needs an object payload.")

        if payload.get("original_transaction_id") != original["transaction_id"]:
            raise ValueError(
                "Refund references a different original transaction."
            )

        if event.get("correlation_id") != original["correlation_id"]:
            raise ValueError(
                "Refund must share the original correlation_id."
            )

        refund_id = payload.get("refund_id")

        if not isinstance(refund_id, str) or not refund_id:
            raise ValueError("Refund event has an invalid refund_id.")

        by_refund_id.setdefault(refund_id, []).append(event)

    groups = {}
    transaction_ids_seen = {}
    latest = None

    for refund_id, events in by_refund_id.items():
        events = sorted(events, key=lambda e: e.get("event_sequence", 0))

        transaction_ids = {e.get("transaction_id") for e in events}

        if len(transaction_ids) != 1 or None in transaction_ids:
            raise ValueError(
                f"Refund {refund_id} must belong to exactly one transaction."
            )

        transaction_id = next(iter(transaction_ids))

        if transaction_id in transaction_ids_seen:
            raise ValueError(
                f"Transaction {transaction_id} carries more than one refund."
            )

        if transaction_id == original["transaction_id"]:
            raise ValueError("A refund needs its own transaction_id.")

        transaction_ids_seen[transaction_id] = refund_id

        types = [e["event_type"] for e in events]

        if types not in (
            ["REFUND_REQUESTED"],
            ["REFUND_REQUESTED", "REFUND_COMPLETED"],
            ["REFUND_REQUESTED", "REFUND_FAILED"],
        ):
            raise ValueError(
                f"Invalid refund lifecycle for refund {refund_id}."
            )

        if [e.get("event_sequence") for e in events] != list(
            range(1, len(events) + 1)
        ):
            raise ValueError(
                f"Refund {refund_id} event sequences must start at 1 "
                "and be contiguous."
            )

        amounts = set()
        timestamps = []

        for event in events:
            payload = event["payload"]

            if payload.get("refund_status") != _STATUS_BY_TYPE[
                event["event_type"]
            ]:
                raise ValueError(
                    f"Refund status does not match event type "
                    f"for refund {refund_id}."
                )

            if payload.get("currency_code") != original["currency"]:
                raise ValueError(
                    "Currencies do not reconcile across refund and payment."
                )

            amounts.add(
                _parse_amount(payload.get("refund_amount"), "refund_amount")
            )
            timestamps.append(
                _parse_timestamp(
                    event.get("event_timestamp"), "event_timestamp"
                )
            )

            if event["event_type"] == "REFUND_FAILED":
                if payload.get("failure_reason") not in FAILURE_REASONS:
                    raise ValueError(
                        f"Failed refund {refund_id} needs a valid "
                        "failure_reason."
                    )
            elif "failure_reason" in payload:
                raise ValueError(
                    "failure_reason is only allowed on failed refunds."
                )

        if len(amounts) != 1:
            raise ValueError(
                f"Refund {refund_id} amount changed between events."
            )

        if any(b <= a for a, b in zip(timestamps, timestamps[1:])):
            raise ValueError(
                f"Refund {refund_id} event timestamps must strictly increase."
            )

        if timestamps[0] <= original["first_capture_timestamp"]:
            raise ValueError("A refund cannot precede the original capture.")

        status = {
            "REFUND_COMPLETED": "COMPLETED",
            "REFUND_FAILED": "FAILED",
        }.get(types[-1], "PENDING")

        groups[refund_id] = {
            "transaction_id": transaction_id,
            "amount": next(iter(amounts)),
            "status": status,
            "events": events,
        }

        group_latest = max(timestamps)
        latest = group_latest if latest is None else max(latest, group_latest)

    return groups, latest


def _active_refunded(groups: dict) -> Decimal:
    """Amount held by refunds that are requested or completed."""
    return sum(
        (g["amount"] for g in groups.values() if g["status"] != "FAILED"),
        Decimal("0"),
    )


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

def get_refundable_amount_minor(
    original_events: list[dict],
    previous_refund_events: list[dict] | None = None,
) -> int:
    """Return the amount (in minor units) that can still be refunded."""
    original = _summarize_original(original_events)
    groups, _ = _group_refunds(previous_refund_events, original)

    remaining = original["captured"] - _active_refunded(groups)

    if remaining <= 0:
        return 0

    return int(remaining.scaleb(original["exponent"]))


def create_refund(
    original_events: list[dict],
    refund_amount_minor: int | None = None,
    previous_refund_events: list[dict] | None = None,
    delay: timedelta = timedelta(0),
    processing_delay: timedelta = timedelta(0),
    failure_reason: str | None = None,
) -> list[dict]:
    """
    Create one refund as two events: REFUND_REQUESTED, then the outcome.

    original_events:
        The original payment's lifecycle events (authorization, captures, ...).
    refund_amount_minor:
        Amount to refund in minor units. Defaults to everything still
        refundable.
    previous_refund_events:
        Events of refunds already issued against this payment, so the
        aggregate refunded amount can be enforced.
    delay:
        Time between the latest earlier event (of the payment or of a previous
        refund) and this refund request.
    processing_delay:
        Time between the request and its outcome.
    failure_reason:
        When given, the refund fails with this reason and does not use up
        refundable amount.

    The same inputs always produce the same events.
    """
    _validate_delay(delay, "delay")
    _validate_delay(processing_delay, "processing_delay")

    if failure_reason is not None and failure_reason not in FAILURE_REASONS:
        raise ValueError(
            f"failure_reason must be one of {sorted(FAILURE_REASONS)}."
        )

    original = _summarize_original(original_events)
    groups, latest_refund_timestamp = _group_refunds(
        previous_refund_events, original
    )

    exponent = original["exponent"]
    remaining = original["captured"] - _active_refunded(groups)

    if remaining <= 0:
        raise ValueError(
            "Original transaction has no refundable amount remaining."
        )

    remaining_minor = int(remaining.scaleb(exponent))

    if refund_amount_minor is None:
        refund_amount_minor = remaining_minor

    if (
        isinstance(refund_amount_minor, bool)
        or not isinstance(refund_amount_minor, int)
        or refund_amount_minor <= 0
    ):
        raise ValueError("refund_amount_minor must be a positive integer.")

    if refund_amount_minor > remaining_minor:
        raise ValueError(
            "Refund amount exceeds the refundable amount."
        )

    refund_number = len(groups) + 1
    original_id = original["transaction_id"]
    refund_id = f"rfd-{original_id}-{refund_number:03d}"
    refund_transaction_id = f"refund-{original_id}-{refund_number:03d}"

    if refund_id in groups:
        raise ValueError("Refund identifier already exists.")

    base = original["last_timestamp"]

    if latest_refund_timestamp is not None:
        base = max(base, latest_refund_timestamp)

    requested_at = base + delay + _ONE_MILLISECOND
    outcome_at = requested_at + processing_delay + _ONE_MILLISECOND

    amount_text = _format_amount(
        Decimal(refund_amount_minor).scaleb(-exponent), exponent
    )

    outcome_type = (
        "REFUND_FAILED" if failure_reason else "REFUND_COMPLETED"
    )

    def build(sequence: int, event_type: str, timestamp: datetime) -> dict:
        payload = {
            "refund_id": refund_id,
            "original_transaction_id": original_id,
            "refund_amount": amount_text,
            "currency_code": original["currency"],
            "refund_status": _STATUS_BY_TYPE[event_type],
        }

        if event_type == "REFUND_FAILED":
            payload["failure_reason"] = failure_reason

        return {
            "event_id": str(
                uuid5(
                    NAMESPACE_URL,
                    f"gpnip:refund:{refund_id}:{event_type}",
                )
            ),
            "transaction_id": refund_transaction_id,
            "correlation_id": original["correlation_id"],
            "event_type": event_type,
            "event_timestamp": timestamp.isoformat(timespec="microseconds"),
            "event_sequence": sequence,
            "schema_version": REFUND_SCHEMA_VERSION,
            "source_system": REFUND_SOURCE_SYSTEM,
            "payload": payload,
        }

    return [
        build(1, "REFUND_REQUESTED", requested_at),
        build(2, outcome_type, outcome_at),
    ]


def reconcile_refunds(
    original_events: list[dict],
    refund_events: list[dict],
) -> dict:
    """
    Reconcile all refunds against their original payment.

    Checks that every refund references the original transaction and shares its
    correlation_id, uses the same currency, follows a valid refund lifecycle,
    does not precede the original capture, and that active refunds in aggregate
    do not exceed the captured amount.
    """
    if not isinstance(refund_events, list) or not refund_events:
        raise ValueError("refund_events must be a non-empty list.")

    original = _summarize_original(original_events)
    groups, _ = _group_refunds(refund_events, original)

    exponent = original["exponent"]
    captured = original["captured"]

    active = _active_refunded(groups)

    if active > captured:
        raise ValueError(
            "Total refunded amount exceeds the captured amount."
        )

    def total(status: str) -> Decimal:
        return sum(
            (g["amount"] for g in groups.values() if g["status"] == status),
            Decimal("0"),
        )

    completed = total("COMPLETED")
    pending = total("PENDING")
    remaining = captured - active

    return {
        "original_transaction_id": original["transaction_id"],
        "correlation_id": original["correlation_id"],
        "currency": original["currency"],
        "captured_amount": _format_amount(captured, exponent),
        "refunded_amount": _format_amount(completed, exponent),
        "pending_amount": _format_amount(pending, exponent),
        "remaining_refundable": _format_amount(remaining, exponent),
        "refund_count": sum(
            1 for g in groups.values() if g["status"] == "COMPLETED"
        ),
        "failed_refund_count": sum(
            1 for g in groups.values() if g["status"] == "FAILED"
        ),
        "fully_refunded": remaining == 0 and pending == 0,
        "reconciled": True,
    }
