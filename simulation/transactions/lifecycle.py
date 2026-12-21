
from collections import defaultdict

from simulation.disputes.states import (
    CHARGEBACK_STATUSES,
    EVENT_TYPE_BY_STATUS,
    STATUSES_BY_EVENT_TYPE,
    VALID_STATUS_SEQUENCES,
)
from simulation.transactions.event_types import (
    ALLOWED_EVENT_TYPES,
    AUTHORIZATION_TYPES,
    DISPUTE_TYPES,
    FRAUD_SIGNAL_TYPES,
    LINKED_TRANSACTION_TYPES,
    PRE_AUTHORIZATION_TYPES,
    REFUND_TYPES,
    REVERSAL_TYPES,
    VALID_AUTHENTICATION_SEQUENCES,
)

REFUND_STATUS_BY_EVENT_TYPE = {
    "REFUND_REQUESTED": "REQUESTED",
    "REFUND_COMPLETED": "COMPLETED",
    "REFUND_FAILED": "FAILED",
}

REVERSAL_STATUS_BY_EVENT_TYPE = {
    "REVERSAL_REQUESTED": "REQUESTED",
    "REVERSAL_COMPLETED": "COMPLETED",
}


def validate_transaction_lifecycle(events: list[dict]) -> None:
    """
    Validate payment lifecycle events grouped by transaction_id.

    Supports:
        Optional pre-authorization events (for example authentication
        challenges) that precede the authorization decision.
        Refund transactions: REFUND_REQUESTED followed by at most one
        REFUND_COMPLETED or REFUND_FAILED. Reversal transactions:
        REVERSAL_REQUESTED followed by at most one REVERSAL_COMPLETED.
        Refunds and reversals are their own transactions; their link to the
        original payment is checked by reconcile_refunds and
        reconcile_reversals.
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

    if event_types[0] in REVERSAL_TYPES:
        _validate_reversal_transaction(transaction_id, ordered_events)
        return

    if event_types[0] in DISPUTE_TYPES:
        _validate_dispute_transaction(transaction_id, ordered_events)
        return

    if event_types[0] in FRAUD_SIGNAL_TYPES:
        _validate_fraud_signal_transaction(transaction_id, ordered_events)
        return

    if any(
        event_type in LINKED_TRANSACTION_TYPES for event_type in event_types
    ):
        raise ValueError(
            f"Invalid transition for transaction {transaction_id}: "
            "refund, reversal and dispute events cannot be part of a "
            "payment lifecycle."
        )

    # Pre-authorization events (if any) must come first.
    pre_authorization_count = 0

    while (
        pre_authorization_count < len(event_types)
        and event_types[pre_authorization_count] in PRE_AUTHORIZATION_TYPES
    ):
        pre_authorization_count += 1

    if pre_authorization_count and (
        event_types[:pre_authorization_count]
        not in VALID_AUTHENTICATION_SEQUENCES
    ):
        raise ValueError(
            f"Invalid authentication sequence for transaction "
            f"{transaction_id}: {event_types[:pre_authorization_count]}"
        )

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


def _validate_linked_transaction(
    transaction_id: str,
    ordered_events: list[dict],
    *,
    label: str,
    id_field: str,
    status_field: str | None,
    status_by_event_type: dict[str, str] | None,
    valid_type_sequences: list[list[str]],
) -> None:
    """
    Validate a transaction that links back to an original payment.

    Refunds, reversals, disputes and fraud signals share this shape: a short
    run of events, with the link to the original payment in the payload.
    ``status_field`` is None for events that carry no status.
    """
    title = label.capitalize()
    event_types = [event["event_type"] for event in ordered_events]

    if event_types not in valid_type_sequences:
        raise ValueError(
            f"Invalid {label} lifecycle for transaction {transaction_id}: "
            f"unexpected event order {event_types}."
        )

    if [event["event_sequence"] for event in ordered_events] != list(
        range(1, len(ordered_events) + 1)
    ):
        raise ValueError(
            f"Invalid {label} lifecycle for transaction {transaction_id}: "
            "event sequences must start at 1 and be contiguous."
        )

    linked_ids = set()

    for event in ordered_events:
        payload = event["payload"]

        linked_id = payload.get(id_field)

        if not isinstance(linked_id, str) or not linked_id:
            raise ValueError(
                f"Missing {label} ID for transaction {transaction_id}."
            )

        linked_ids.add(linked_id)

        original_id = payload.get("original_transaction_id")

        if not isinstance(original_id, str) or not original_id:
            raise ValueError(
                f"Missing original transaction for {label} {transaction_id}."
            )

        if original_id == transaction_id:
            raise ValueError(
                f"{title} {transaction_id} cannot reference itself "
                "as the original transaction."
            )

        if status_field is not None:
            allowed_statuses = status_by_event_type[event["event_type"]]

            if isinstance(allowed_statuses, str):
                allowed_statuses = {allowed_statuses}

            if payload.get(status_field) not in allowed_statuses:
                raise ValueError(
                    f"{title} status does not match event type for "
                    f"transaction {transaction_id}."
                )

    if len(linked_ids) != 1:
        raise ValueError(
            f"All events of {label} transaction {transaction_id} "
            f"must share one {id_field}."
        )


def _validate_refund_transaction(
    transaction_id: str,
    ordered_events: list[dict],
) -> None:
    _validate_linked_transaction(
        transaction_id,
        ordered_events,
        label="refund",
        id_field="refund_id",
        status_field="refund_status",
        status_by_event_type=REFUND_STATUS_BY_EVENT_TYPE,
        valid_type_sequences=[
            ["REFUND_REQUESTED"],
            ["REFUND_REQUESTED", "REFUND_COMPLETED"],
            ["REFUND_REQUESTED", "REFUND_FAILED"],
        ],
    )


def _validate_reversal_transaction(
    transaction_id: str,
    ordered_events: list[dict],
) -> None:
    _validate_linked_transaction(
        transaction_id,
        ordered_events,
        label="reversal",
        id_field="reversal_id",
        status_field="reversal_status",
        status_by_event_type=REVERSAL_STATUS_BY_EVENT_TYPE,
        valid_type_sequences=[
            ["REVERSAL_REQUESTED"],
            ["REVERSAL_REQUESTED", "REVERSAL_COMPLETED"],
        ],
    )


def _validate_fraud_signal_transaction(
    transaction_id: str,
    ordered_events: list[dict],
) -> None:
    _validate_linked_transaction(
        transaction_id,
        ordered_events,
        label="fraud signal",
        id_field="signal_id",
        status_field=None,
        status_by_event_type=None,
        valid_type_sequences=[["FRAUD_SIGNAL_RAISED"]],
    )


def _validate_dispute_transaction(
    transaction_id: str,
    ordered_events: list[dict],
) -> None:
    """A dispute is one transaction that moves through legal statuses."""
    statuses = [
        event["payload"].get("dispute_status") for event in ordered_events
    ]

    if statuses not in VALID_STATUS_SEQUENCES:
        raise ValueError(
            f"Invalid dispute lifecycle for transaction {transaction_id}: "
            f"unexpected status order {statuses}."
        )

    _validate_linked_transaction(
        transaction_id,
        ordered_events,
        label="dispute",
        id_field="dispute_id",
        status_field="dispute_status",
        status_by_event_type=STATUSES_BY_EVENT_TYPE,
        valid_type_sequences=[
            [EVENT_TYPE_BY_STATUS[status] for status in sequence]
            for sequence in VALID_STATUS_SEQUENCES
        ],
    )

    chargeback_ids = set()

    for event, status in zip(ordered_events, statuses):
        has_chargeback_id = "chargeback_id" in event["payload"]

        if (status in CHARGEBACK_STATUSES) != has_chargeback_id:
            raise ValueError(
                f"Dispute {transaction_id}: chargeback_id is required on "
                "chargeback events and not allowed on dispute events."
            )

        if has_chargeback_id:
            chargeback_ids.add(event["payload"]["chargeback_id"])

    if len(chargeback_ids) > 1:
        raise ValueError(
            f"Dispute {transaction_id} must keep one chargeback_id."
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
