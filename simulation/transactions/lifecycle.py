
from collections import defaultdict

from simulation.transactions.event_types import (
    ALLOWED_EVENT_TYPES,
    AUTHORIZATION_TYPES,
    PRE_AUTHORIZATION_TYPES,
    REFUND_TYPES,
)

REFUND_STATUS_BY_EVENT_TYPE = {
    "REFUND_REQUESTED": "REQUESTED",
    "REFUND_COMPLETED": "COMPLETED",
    "REFUND_FAILED": "FAILED",
}


def validate_transaction_lifecycle(events: list[dict]) -> None:
    """
    Validate payment lifecycle events grouped by transaction_id.

    Supports:
        Optional pre-authorization events (for example authentication
        challenges) that precede the authorization decision.
        Refund transactions: REFUND_REQUESTED followed by at most one
        REFUND_COMPLETED or REFUND_FAILED. A refund is its own transaction;
        its link to the original payment is checked by
        simulation.refunds.engine.reconcile_refunds.
        One authorization per transaction.
        Multiple captures per authorization.
        One clearing per capture.
        One settlement per clearing.

    Events may arrive out of order. event_sequence determines their order.
    """
    if not isinstance(events, list) or not events:
        raise ValueError("No events supplied.")

    transactions = defaultdict(list)

    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Every event must be a dictionary.")

        transaction_id = event.get("transaction_id")

        if not isinstance(transaction_id, str) or not transaction_id:
            raise ValueError("Event is missing transaction_id.")

        event_type = event.get("event_type")

        if event_type not in ALLOWED_EVENT_TYPES:
            raise ValueError(f"Unsupported event type: {event_type}")

        if not isinstance(event.get("payload"), dict):
            raise ValueError(
                f"Invalid payload for transaction {transaction_id}."
            )

        transactions[transaction_id].append(event)

    for transaction_id, transaction_events in transactions.items():
        _validate_transaction(transaction_id, transaction_events)


def _validate_transaction(
    transaction_id: str,
    transaction_events: list[dict],
) -> None:
    sequences = [
        event.get("event_sequence")
        for event in transaction_events
    ]

    if any(
        not isinstance(sequence, int)
        or isinstance(sequence, bool)
        or sequence < 1
        for sequence in sequences
    ):
        raise ValueError(
            f"Invalid event sequence for transaction {transaction_id}."
        )

    if len(sequences) != len(set(sequences)):
        raise ValueError(
            f"Duplicate event sequence for transaction {transaction_id}."
        )

    ordered_events = sorted(
        transaction_events,
        key=lambda event: event["event_sequence"],
    )

    event_types = [
        event["event_type"]
        for event in ordered_events
    ]

    if event_types[0] in REFUND_TYPES:
        _validate_refund_transaction(transaction_id, ordered_events)
        return

    if any(event_type in REFUND_TYPES for event_type in event_types):
        raise ValueError(
            f"Invalid transition for transaction {transaction_id}: "
            "refund events cannot be part of a payment lifecycle."
        )

    # Pre-authorization events (if any) must come first.
    pre_authorization_count = 0

    while (
        pre_authorization_count < len(event_types)
        and event_types[pre_authorization_count] in PRE_AUTHORIZATION_TYPES
    ):
        pre_authorization_count += 1

    if (
        pre_authorization_count >= len(event_types)
        or event_types[pre_authorization_count] not in AUTHORIZATION_TYPES
    ):
        raise ValueError(
            f"Transaction {transaction_id} must start with authorization."
        )

    lifecycle_events = ordered_events[pre_authorization_count:]
    event_types = event_types[pre_authorization_count:]

    if any(event_type in PRE_AUTHORIZATION_TYPES for event_type in event_types):
        raise ValueError(
            f"Invalid transition for transaction {transaction_id}: "
            "pre-authorization events cannot follow the authorization."
        )

    authorization_events = [
        event for event in lifecycle_events
        if event["event_type"] in AUTHORIZATION_TYPES
    ]

    if len(authorization_events) != 1:
        raise ValueError(
            f"Transaction {transaction_id} must have exactly one authorization."
        )

    authorization_type = authorization_events[0]["event_type"]

    if authorization_type == "AUTHORIZATION_DECLINED":
        if len(lifecycle_events) != 1:
            raise ValueError(
                f"Invalid transition for transaction {transaction_id}: "
                "AUTHORIZATION_DECLINED cannot have subsequent events."
            )
        return

    stage_order = {
        "AUTHORIZATION_APPROVED": 0,
        "CAPTURE_COMPLETED": 1,
        "CLEARING_ACCEPTED": 2,
        "SETTLEMENT_COMPLETED": 3,
    }

    stages = [stage_order[event_type] for event_type in event_types]

    if stages != sorted(stages):
        raise ValueError(
            f"Invalid lifecycle stage ordering for transaction {transaction_id}."
        )

    _validate_references(transaction_id, lifecycle_events)


def _validate_refund_transaction(
    transaction_id: str,
    ordered_events: list[dict],
) -> None:
    """Validate the events of one refund transaction (already sequenced)."""
    event_types = [event["event_type"] for event in ordered_events]

    if event_types not in (
        ["REFUND_REQUESTED"],
        ["REFUND_REQUESTED", "REFUND_COMPLETED"],
        ["REFUND_REQUESTED", "REFUND_FAILED"],
    ):
        raise ValueError(
            f"Invalid refund lifecycle for transaction {transaction_id}: "
            "expected REFUND_REQUESTED followed by at most one "
            "REFUND_COMPLETED or REFUND_FAILED."
        )

    if [event["event_sequence"] for event in ordered_events] != list(
        range(1, len(ordered_events) + 1)
    ):
        raise ValueError(
            f"Invalid refund lifecycle for transaction {transaction_id}: "
            "event sequences must start at 1 and be contiguous."
        )

    refund_ids = set()

    for event in ordered_events:
        payload = event["payload"]

        refund_id = payload.get("refund_id")

        if not isinstance(refund_id, str) or not refund_id:
            raise ValueError(
                f"Missing refund ID for transaction {transaction_id}."
            )

        refund_ids.add(refund_id)

        original_id = payload.get("original_transaction_id")

        if not isinstance(original_id, str) or not original_id:
            raise ValueError(
                f"Missing original transaction for refund {transaction_id}."
            )

        if original_id == transaction_id:
            raise ValueError(
                f"Refund {transaction_id} cannot reference itself "
                "as the original transaction."
            )

        expected_status = REFUND_STATUS_BY_EVENT_TYPE[event["event_type"]]

        if payload.get("refund_status") != expected_status:
            raise ValueError(
                f"Refund status does not match event type for "
                f"transaction {transaction_id}."
            )

    if len(refund_ids) != 1:
        raise ValueError(
            f"All events of refund transaction {transaction_id} "
            "must share one refund_id."
        )


def _validate_references(
    transaction_id: str,
    events: list[dict],
) -> None:
    """Validate lifecycle references and one-to-one downstream relationships."""

    authorization = events[0]
    authorization_payload = authorization["payload"]

    authorization_id = authorization_payload.get("authorization_id")

    if not isinstance(authorization_id, str) or not authorization_id:
        raise ValueError(
            f"Missing authorization ID for transaction {transaction_id}."
        )

    captures_by_id = {}
    clearings_by_id = {}
    cleared_capture_ids = set()
    settled_clearing_ids = set()

    for event in events[1:]:
        event_type = event["event_type"]
        payload = event["payload"]

        if event_type == "CAPTURE_COMPLETED":
            if payload.get("authorization_id") != authorization_id:
                raise ValueError(
                    f"Capture references the wrong authorization "
                    f"for transaction {transaction_id}."
                )

            capture_id = payload.get("capture_id")

            if not isinstance(capture_id, str) or not capture_id:
                raise ValueError(
                    f"Missing capture ID for transaction {transaction_id}."
                )

            if capture_id in captures_by_id:
                raise ValueError(
                    f"Duplicate capture ID for transaction {transaction_id}."
                )

            captures_by_id[capture_id] = event

        elif event_type == "CLEARING_ACCEPTED":
            capture_id = payload.get("capture_id")

            if capture_id not in captures_by_id:
                raise ValueError(
                    f"Clearing references the wrong capture "
                    f"for transaction {transaction_id}."
                )

            if capture_id in cleared_capture_ids:
                raise ValueError(
                    f"Multiple clearing records reference the same capture "
                    f"for transaction {transaction_id}."
                )

            clearing_id = payload.get("clearing_id")

            if not isinstance(clearing_id, str) or not clearing_id:
                raise ValueError(
                    f"Missing clearing ID for transaction {transaction_id}."
                )

            if clearing_id in clearings_by_id:
                raise ValueError(
                    f"Duplicate clearing ID for transaction {transaction_id}."
                )

            cleared_capture_ids.add(capture_id)
            clearings_by_id[clearing_id] = event

        elif event_type == "SETTLEMENT_COMPLETED":
            clearing_id = payload.get("clearing_id")

            if clearing_id not in clearings_by_id:
                raise ValueError(
                    f"Settlement references the wrong clearing record "
                    f"for transaction {transaction_id}."
                )

            if clearing_id in settled_clearing_ids:
                raise ValueError(
                    f"Multiple settlements reference the same clearing "
                    f"for transaction {transaction_id}."
                )

            settled_clearing_ids.add(clearing_id)
