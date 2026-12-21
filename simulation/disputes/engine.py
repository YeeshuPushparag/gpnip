"""Dispute and chargeback engine.

A dispute is a cardholder's challenge of a captured payment. Like refunds and
reversals it is its own transaction: it has its own ``transaction_id``, shares
the original payment's ``correlation_id`` and points back to the original
through ``original_transaction_id``. Its events move through these statuses
(see ``simulation/disputes/states.py``):

    DISPUTE_OPENED
      -> DISPUTE_UPDATED (UNDER_REVIEW) -> DISPUTE_UPDATED (WITHDRAWN)
      -> CHARGEBACK_INITIATED -> CHARGEBACK_COMPLETED   cardholder wins
                              -> CHARGEBACK_REVERSED    merchant wins

Rules:

* The original must be an approved authorization with at least one capture.
* A dispute must open after the first capture and within ``DISPUTE_WINDOW`` of
  the last one.
* Disputes hold their amount until they end in the merchant's favour
  (withdrawn, or chargeback reversed). Active disputes plus requested or
  completed refunds cannot exceed the captured amount, so money is never
  recovered twice. The refund engine honours this too: pass a payment's
  dispute events to ``create_refund``.

Not modelled yet: the settlement debit or credit that follows a completed or
reversed chargeback.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

from simulation.disputes.amounts import active_disputed_amount
from simulation.disputes.states import (
    ALL_STATUSES,
    CHARGEBACK_STATUSES,
    DISPUTE_REASONS,
    EVENT_TYPE_BY_STATUS,
    INACTIVE_STATUSES,
    TRANSITIONS,
    VALID_STATUS_SEQUENCES,
)
from simulation.refunds.engine import refunded_amount_for_payment
from simulation.transactions.common import (
    exponent_of,
    format_amount,
    parse_amount,
    parse_timestamp,
    validate_delay,
)
from simulation.transactions.event_types import DISPUTE_TYPES
from simulation.transactions.payment_summary import summarize_payment

DISPUTE_SCHEMA_VERSION = "1.1"
DISPUTE_SOURCE_SYSTEM = "dispute_service"
CHARGEBACK_SOURCE_SYSTEM = "chargeback_service"

DISPUTE_WINDOW = timedelta(days=120)

_ONE_MILLISECOND = timedelta(milliseconds=1)


# --------------------------------------------------------------------------
# Original payment
# --------------------------------------------------------------------------

def _summarize_original(original_events) -> dict:
    """Validate the original payment's events; it must have been captured."""
    summary = summarize_payment(original_events)

    if summary["first_capture_timestamp"] is None:
        raise ValueError(
            "Original transaction has no completed capture to dispute."
        )

    return summary


# --------------------------------------------------------------------------
# Existing disputes
# --------------------------------------------------------------------------

def _parse_dispute(events: list[dict]) -> dict:
    """
    Validate the events of one dispute and describe it.

    Checks only what can be checked from the dispute alone; checks against the
    original payment are made by ``_group_disputes``.
    """
    events = sorted(events, key=lambda e: e.get("event_sequence", 0))

    payloads = [e["payload"] for e in events]
    dispute_id = payloads[0].get("dispute_id")

    transaction_ids = {e.get("transaction_id") for e in events}

    if len(transaction_ids) != 1 or None in transaction_ids:
        raise ValueError(
            f"Dispute {dispute_id} must belong to exactly one transaction."
        )

    statuses = [p.get("dispute_status") for p in payloads]

    if statuses not in VALID_STATUS_SEQUENCES:
        raise ValueError(
            f"Invalid dispute lifecycle for dispute {dispute_id}: "
            f"unexpected status order {statuses}."
        )

    for event, status in zip(events, statuses):
        if event["event_type"] != EVENT_TYPE_BY_STATUS[status]:
            raise ValueError(
                f"Dispute status does not match event type "
                f"for dispute {dispute_id}."
            )

    if [e.get("event_sequence") for e in events] != list(
        range(1, len(events) + 1)
    ):
        raise ValueError(
            f"Dispute {dispute_id} event sequences must start at 1 "
            "and be contiguous."
        )

    for field in (
        "original_transaction_id",
        "disputed_amount",
        "currency_code",
        "dispute_reason_code",
    ):
        if len({p.get(field) for p in payloads}) != 1:
            raise ValueError(
                f"Dispute {dispute_id} {field} changed between events."
            )

    if payloads[0].get("dispute_reason_code") not in DISPUTE_REASONS:
        raise ValueError(
            f"Dispute {dispute_id} needs a valid dispute_reason_code."
        )

    chargeback_ids = set()

    for payload, status in zip(payloads, statuses):
        if (status in CHARGEBACK_STATUSES) != ("chargeback_id" in payload):
            raise ValueError(
                f"Dispute {dispute_id}: chargeback_id is required on "
                "chargeback events and not allowed on dispute events."
            )

        if "chargeback_id" in payload:
            chargeback_ids.add(payload["chargeback_id"])

    if len(chargeback_ids) > 1:
        raise ValueError(
            f"Dispute {dispute_id} must keep one chargeback_id."
        )

    timestamps = [
        parse_timestamp(e.get("event_timestamp"), "event_timestamp")
        for e in events
    ]

    if any(b <= a for a, b in zip(timestamps, timestamps[1:])):
        raise ValueError(
            f"Dispute {dispute_id} event timestamps must strictly increase."
        )

    amount_text = payloads[0]["disputed_amount"]

    return {
        "dispute_id": dispute_id,
        "transaction_id": next(iter(transaction_ids)),
        "original_transaction_id": payloads[0]["original_transaction_id"],
        "correlation_id": events[0].get("correlation_id"),
        "amount": parse_amount(amount_text, "disputed_amount"),
        "amount_text": amount_text,
        "currency": payloads[0]["currency_code"],
        "reason": payloads[0]["dispute_reason_code"],
        "status": statuses[-1],
        "chargeback_id": next(iter(chargeback_ids), None),
        "events": events,
        "timestamps": timestamps,
    }


def _group_disputes(dispute_events, original: dict) -> dict[str, dict]:
    """Validate dispute events against the original payment; group them."""
    if dispute_events is None:
        dispute_events = []

    if not isinstance(dispute_events, list):
        raise ValueError("dispute events must be a list.")

    by_dispute_id: dict[str, list[dict]] = {}

    for event in dispute_events:
        if not isinstance(event, dict):
            raise ValueError("Every dispute event must be an event object.")

        if event.get("event_type") not in DISPUTE_TYPES:
            raise ValueError(
                "Only dispute events can be supplied as disputes."
            )

        payload = event.get("payload")

        if not isinstance(payload, dict):
            raise ValueError("Every dispute event needs an object payload.")

        if payload.get("original_transaction_id") != original["transaction_id"]:
            raise ValueError(
                "Dispute references a different original transaction."
            )

        if event.get("correlation_id") != original["correlation_id"]:
            raise ValueError(
                "Dispute must share the original correlation_id."
            )

        dispute_id = payload.get("dispute_id")

        if not isinstance(dispute_id, str) or not dispute_id:
            raise ValueError("Dispute event has an invalid dispute_id.")

        by_dispute_id.setdefault(dispute_id, []).append(event)

    groups = {}
    transaction_ids_seen = set()

    for dispute_id, events in by_dispute_id.items():
        dispute = _parse_dispute(events)

        if dispute["transaction_id"] in transaction_ids_seen:
            raise ValueError(
                f"Transaction {dispute['transaction_id']} carries more "
                "than one dispute."
            )

        if dispute["transaction_id"] == original["transaction_id"]:
            raise ValueError("A dispute needs its own transaction_id.")

        transaction_ids_seen.add(dispute["transaction_id"])

        if dispute["currency"] != original["currency"]:
            raise ValueError(
                "Currencies do not reconcile across dispute and payment."
            )

        opened_at = dispute["timestamps"][0]

        if opened_at <= original["first_capture_timestamp"]:
            raise ValueError("A dispute cannot precede the original capture.")

        if opened_at - original["last_capture_timestamp"] > DISPUTE_WINDOW:
            raise ValueError(
                "Dispute was opened after the dispute window closed."
            )

        groups[dispute_id] = dispute

    return groups


def _active_amount(groups: dict[str, dict]) -> Decimal:
    return sum(
        (g["amount"] for g in groups.values()
         if g["status"] not in INACTIVE_STATUSES),
        Decimal("0"),
    )


def _build_event(dispute: dict, status: str, sequence: int,
                 timestamp: datetime, chargeback_id: str | None) -> dict:
    event_type = EVENT_TYPE_BY_STATUS[status]

    payload = {
        "dispute_id": dispute["dispute_id"],
        "original_transaction_id": dispute["original_transaction_id"],
        "dispute_reason_code": dispute["reason"],
        "disputed_amount": dispute["amount_text"],
        "currency_code": dispute["currency"],
        "dispute_status": status,
    }

    if status in CHARGEBACK_STATUSES:
        payload["chargeback_id"] = chargeback_id

    return {
        "event_id": str(
            uuid5(
                NAMESPACE_URL,
                f"gpnip:dispute:{dispute['dispute_id']}:{event_type}:{status}",
            )
        ),
        "transaction_id": dispute["transaction_id"],
        "correlation_id": dispute["correlation_id"],
        "event_type": event_type,
        "event_timestamp": timestamp.isoformat(timespec="microseconds"),
        "event_sequence": sequence,
        "schema_version": DISPUTE_SCHEMA_VERSION,
        "source_system": (
            CHARGEBACK_SOURCE_SYSTEM
            if status in CHARGEBACK_STATUSES
            else DISPUTE_SOURCE_SYSTEM
        ),
        "payload": payload,
    }


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

def _disputable(original: dict, groups: dict, refund_events) -> Decimal:
    refunded = refunded_amount_for_payment(
        refund_events, original["transaction_id"], original["currency"]
    )

    return original["captured"] - refunded - _active_amount(groups)


def get_disputable_amount_minor(
    original_events: list[dict],
    previous_dispute_events: list[dict] | None = None,
    refund_events: list[dict] | None = None,
) -> int:
    """Return the amount (in minor units) that can still be disputed."""
    original = _summarize_original(original_events)
    groups = _group_disputes(previous_dispute_events, original)

    remaining = _disputable(original, groups, refund_events)

    if remaining <= 0:
        return 0

    return int(remaining.scaleb(original["exponent"]))


def open_dispute(
    original_events: list[dict],
    disputed_amount_minor: int | None = None,
    reason: str = "PRODUCT_NOT_RECEIVED",
    previous_dispute_events: list[dict] | None = None,
    refund_events: list[dict] | None = None,
    delay: timedelta = timedelta(0),
) -> list[dict]:
    """
    Open a dispute: returns one DISPUTE_OPENED event.

    original_events:
        The original payment's lifecycle events (must include a capture).
    disputed_amount_minor:
        Amount to dispute in minor units. Defaults to everything still
        disputable.
    previous_dispute_events / refund_events:
        Disputes and refunds already made against this payment, so money is not
        recovered twice.
    delay:
        Time between the last event of the original payment and the dispute.

    Move the dispute forward with ``advance_dispute``.
    """
    validate_delay(delay, "delay")

    if reason not in DISPUTE_REASONS:
        raise ValueError(f"reason must be one of {sorted(DISPUTE_REASONS)}.")

    original = _summarize_original(original_events)
    groups = _group_disputes(previous_dispute_events, original)

    exponent = original["exponent"]
    remaining = _disputable(original, groups, refund_events)

    if remaining <= 0:
        raise ValueError(
            "Original transaction has no disputable amount remaining."
        )

    remaining_minor = int(remaining.scaleb(exponent))

    if disputed_amount_minor is None:
        disputed_amount_minor = remaining_minor

    if (
        isinstance(disputed_amount_minor, bool)
        or not isinstance(disputed_amount_minor, int)
        or disputed_amount_minor <= 0
    ):
        raise ValueError("disputed_amount_minor must be a positive integer.")

    if disputed_amount_minor > remaining_minor:
        raise ValueError("Dispute amount exceeds the disputable amount.")

    number = len(groups) + 1
    original_id = original["transaction_id"]
    dispute_id = f"dsp-{original_id}-{number:03d}"

    if dispute_id in groups:
        raise ValueError("Dispute identifier already exists.")

    opened_at = original["last_timestamp"] + delay + _ONE_MILLISECOND

    if opened_at - original["last_capture_timestamp"] > DISPUTE_WINDOW:
        raise ValueError("The dispute window has closed for this payment.")

    dispute = {
        "dispute_id": dispute_id,
        "transaction_id": f"dispute-{original_id}-{number:03d}",
        "original_transaction_id": original_id,
        "correlation_id": original["correlation_id"],
        "amount_text": format_amount(
            Decimal(disputed_amount_minor).scaleb(-exponent), exponent
        ),
        "currency": original["currency"],
        "reason": reason,
    }

    return [_build_event(dispute, "OPENED", 1, opened_at, None)]


def advance_dispute(
    dispute_events: list[dict],
    to_status: str,
    delay: timedelta = timedelta(0),
) -> list[dict]:
    """
    Move one dispute to its next status: returns the one new event.

    dispute_events:
        All events of the dispute so far.
    to_status:
        UNDER_REVIEW, WITHDRAWN, CHARGEBACK_INITIATED, CHARGEBACK_COMPLETED
        or CHARGEBACK_REVERSED. It must be a legal step from the current
        status.
    delay:
        Time since the dispute's latest event.
    """
    validate_delay(delay, "delay")

    if to_status not in ALL_STATUSES or to_status == "OPENED":
        raise ValueError(
            "to_status must be one of "
            f"{sorted(ALL_STATUSES - {'OPENED'})}."
        )

    if not isinstance(dispute_events, list) or not dispute_events:
        raise ValueError("dispute_events must be a non-empty list.")

    for event in dispute_events:
        if (
            not isinstance(event, dict)
            or event.get("event_type") not in DISPUTE_TYPES
            or not isinstance(event.get("payload"), dict)
        ):
            raise ValueError("Only dispute events can be advanced.")

    if len({e["payload"].get("dispute_id") for e in dispute_events}) != 1:
        raise ValueError("dispute_events must belong to one dispute.")

    dispute = _parse_dispute(dispute_events)

    if to_status not in TRANSITIONS[dispute["status"]]:
        raise ValueError(
            f"Dispute cannot move from {dispute['status']} to {to_status}."
        )

    chargeback_id = dispute["chargeback_id"]

    if to_status == "CHARGEBACK_INITIATED":
        chargeback_id = dispute["dispute_id"].replace("dsp-", "cb-", 1)

    timestamp = dispute["timestamps"][-1] + delay + _ONE_MILLISECOND

    return [
        _build_event(
            dispute, to_status, len(dispute["events"]) + 1, timestamp,
            chargeback_id,
        )
    ]


def reconcile_disputes(
    original_events: list[dict],
    dispute_events: list[dict],
    refund_events: list[dict] | None = None,
) -> dict:
    """
    Check a payment's disputes against the payment (and its refunds).

    Returns the amounts by outcome: still open, lost to the cardholder
    (chargeback completed), won back by the merchant (chargeback reversed) and
    withdrawn.
    """
    if not isinstance(dispute_events, list) or not dispute_events:
        raise ValueError("dispute_events must be a non-empty list.")

    original = _summarize_original(original_events)
    groups = _group_disputes(dispute_events, original)

    refunded = refunded_amount_for_payment(
        refund_events, original["transaction_id"], original["currency"]
    )

    active = _active_amount(groups)

    if active + refunded > original["captured"]:
        raise ValueError(
            "Disputes and refunds exceed the captured amount."
        )

    def total(*statuses: str) -> Decimal:
        return sum(
            (g["amount"] for g in groups.values() if g["status"] in statuses),
            Decimal("0"),
        )

    exponent = original["exponent"]

    def text(amount: Decimal) -> str:
        return format_amount(amount, exponent)

    return {
        "original_transaction_id": original["transaction_id"],
        "correlation_id": original["correlation_id"],
        "currency": original["currency"],
        "captured_amount": text(original["captured"]),
        "refunded_amount": text(refunded),
        "dispute_count": len(groups),
        "open_amount": text(
            total("OPENED", "UNDER_REVIEW", "CHARGEBACK_INITIATED")
        ),
        "charged_back_amount": text(total("CHARGEBACK_COMPLETED")),
        "won_amount": text(total("CHARGEBACK_REVERSED")),
        "withdrawn_amount": text(total("WITHDRAWN")),
        "remaining_disputable_amount": text(
            original["captured"] - refunded - active
        ),
        "reconciled": True,
    }
