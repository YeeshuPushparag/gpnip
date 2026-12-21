
from datetime import datetime
from decimal import Decimal, InvalidOperation

from simulation.transactions.event_types import PRE_AUTHORIZATION_TYPES


def _parse_timestamp(value: str, field_name: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")

    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field_name} is invalid.") from exc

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
        raise ValueError(
            f"{field_name} must be positive and finite."
        )

    return amount


def _validate_currency(value: str, field_name: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 3
        or not value.isalpha()
        or value != value.upper()
    ):
        raise ValueError(f"{field_name} must be a valid currency code.")

    return value


def _validate_event_identity(events: list[dict]) -> None:
    transaction_ids = {
        event.get("transaction_id")
        for event in events
    }
    correlation_ids = {
        event.get("correlation_id")
        for event in events
    }

    if len(transaction_ids) != 1 or None in transaction_ids:
        raise ValueError(
            "All events must belong to the same transaction."
        )

    if len(correlation_ids) != 1 or None in correlation_ids:
        raise ValueError(
            "All events must share the same correlation_id."
        )

    event_ids = [event.get("event_id") for event in events]

    if any(
        not isinstance(event_id, str) or not event_id
        for event_id in event_ids
    ):
        raise ValueError("Every event must have a valid event_id.")

    if len(event_ids) != len(set(event_ids)):
        raise ValueError("Duplicate event_id detected.")


def _validate_sequence_and_timestamps(
    events: list[dict],
) -> list[dict]:
    for event in events:
        sequence = event.get("event_sequence")

        if (
            isinstance(sequence, bool)
            or not isinstance(sequence, int)
            or sequence < 1
        ):
            raise ValueError(
                "Every event must have a positive integer sequence."
            )

    ordered = sorted(
        events,
        key=lambda event: event["event_sequence"],
    )

    expected_sequences = list(range(1, len(ordered) + 1))
    actual_sequences = [
        event["event_sequence"]
        for event in ordered
    ]

    if actual_sequences != expected_sequences:
        raise ValueError(
            "Event sequence must be contiguous and start at 1."
        )

    timestamps = [
        _parse_timestamp(
            event.get("event_timestamp"),
            "event_timestamp",
        )
        for event in ordered
    ]

    for previous, current in zip(timestamps, timestamps[1:]):
        if current <= previous:
            raise ValueError(
                "Event timestamps must strictly increase."
            )

    return ordered


def _get_payload(event: dict) -> dict:
    payload = event.get("payload")

    if not isinstance(payload, dict):
        raise ValueError(
            "Every lifecycle event must contain an object payload."
        )

    return payload


def _validate_reference(
    value,
    field_name: str,
) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(
            f"{field_name} must be a non-empty string."
        )

    return value


def _reconcile_declined(
    ordered: list[dict],
    total_event_count: int | None = None,
) -> dict:
    if len(ordered) != 1:
        raise ValueError(
            "A declined transaction cannot contain subsequent events."
        )

    authorization_payload = _get_payload(ordered[0])

    if (
        authorization_payload.get("authorization_status")
        != "DECLINED"
    ):
        raise ValueError(
            "Declined event must have DECLINED authorization status."
        )

    amount = _parse_amount(
        authorization_payload.get("requested_amount"),
        "requested_amount",
    )

    currency = _validate_currency(
        authorization_payload.get("currency_code"),
        "currency_code",
    )

    return {
        "transaction_id": ordered[0]["transaction_id"],
        "correlation_id": ordered[0]["correlation_id"],
        "outcome": "DECLINED",
        "event_count": (
            total_event_count
            if total_event_count is not None
            else 1
        ),
        "amount": str(amount),
        "currency": currency,
        "reconciled": True,
    }


def reconcile_payment_lifecycle(events: list[dict]) -> dict:
    """
    Reconcile one transaction's complete payment lifecycle.

    Supports:
        One approved authorization.
        One or more captures.
        One clearing event per capture.
        One settlement event per clearing.

    Events may arrive in any order. Their sequence numbers,
    timestamps, references, amounts, and currencies are validated.
    """

    if not isinstance(events, list) or not events:
        raise ValueError("events must be a non-empty list.")

    if not all(isinstance(event, dict) for event in events):
        raise ValueError("Every event must be an object.")

    _validate_event_identity(events)

    # Check lifecycle stage counts before sequence continuity.
    # This produces a meaningful error when an event is missing.
    event_types_before_sorting = [
        event.get("event_type") for event in events
    ]

    if "AUTHORIZATION_APPROVED" in event_types_before_sorting:
        authorization_count = event_types_before_sorting.count(
            "AUTHORIZATION_APPROVED"
        )
        capture_count = event_types_before_sorting.count(
            "CAPTURE_COMPLETED"
        )
        clearing_count = event_types_before_sorting.count(
            "CLEARING_ACCEPTED"
        )
        settlement_count = event_types_before_sorting.count(
            "SETTLEMENT_COMPLETED"
        )

        if authorization_count != 1:
            raise ValueError(
                "Invalid payment lifecycle: exactly one approved "
                "authorization is required."
            )

        if capture_count == 0:
            raise ValueError(
                "Invalid payment lifecycle: at least one capture is required."
            )

        if (
            capture_count != clearing_count
            or clearing_count != settlement_count
        ):
            raise ValueError(
                "Invalid payment lifecycle: every capture must have "
                "exactly one clearing and one settlement."
            )

    all_ordered = _validate_sequence_and_timestamps(events)

    # Pre-authorization events (for example authentication challenges)
    # precede the authorization decision. They are validated for identity,
    # sequence and timestamps above; financial reconciliation starts at
    # the authorization.
    pre_authorization_count = 0

    while (
        pre_authorization_count < len(all_ordered)
        and all_ordered[pre_authorization_count].get("event_type")
        in PRE_AUTHORIZATION_TYPES
    ):
        pre_authorization_count += 1

    ordered = all_ordered[pre_authorization_count:]

    if not ordered:
        raise ValueError(
            "Invalid payment lifecycle event sequence: "
            "no authorization decision found."
        )

    event_types = [
        event.get("event_type")
        for event in ordered
    ]

    # Declined authorization is terminal.
    if event_types[0] == "AUTHORIZATION_DECLINED":
        return _reconcile_declined(ordered, len(all_ordered))

    if event_types[0] != "AUTHORIZATION_APPROVED":
        raise ValueError(
            f"Invalid payment lifecycle event sequence: {event_types}"
        )

    # Separate lifecycle stages.
    authorization_events = [
        event for event in ordered
        if event.get("event_type") == "AUTHORIZATION_APPROVED"
    ]

    capture_events = [
        event for event in ordered
        if event.get("event_type") == "CAPTURE_COMPLETED"
    ]

    clearing_events = [
        event for event in ordered
        if event.get("event_type") == "CLEARING_ACCEPTED"
    ]

    settlement_events = [
        event for event in ordered
        if event.get("event_type") == "SETTLEMENT_COMPLETED"
    ]

    if len(authorization_events) != 1:
        raise ValueError(
            "Invalid payment lifecycle: exactly one approved "
            "authorization is required."
        )

    if not capture_events:
        raise ValueError(
            "Invalid payment lifecycle: at least one capture is required."
        )

    if (
        len(capture_events) != len(clearing_events)
        or len(clearing_events) != len(settlement_events)
    ):
        raise ValueError(
            "Invalid payment lifecycle: every capture must have "
            "exactly one clearing and one settlement."
        )

    expected_event_types = (
        ["AUTHORIZATION_APPROVED"]
        + ["CAPTURE_COMPLETED"] * len(capture_events)
        + ["CLEARING_ACCEPTED"] * len(clearing_events)
        + ["SETTLEMENT_COMPLETED"] * len(settlement_events)
    )

    if event_types != expected_event_types:
        raise ValueError(
            f"Invalid payment lifecycle event sequence: {event_types}"
        )

    authorization = authorization_events[0]
    authorization_payload = _get_payload(authorization)

    if (
        authorization_payload.get("authorization_status")
        != "APPROVED"
    ):
        raise ValueError(
            "Authorization status must be APPROVED."
        )

    authorization_id = _validate_reference(
        authorization_payload.get("authorization_id"),
        "authorization_id",
    )

    authorized_amount = _parse_amount(
        authorization_payload.get("requested_amount"),
        "requested_amount",
    )

    authorization_currency = _validate_currency(
        authorization_payload.get("currency_code"),
        "currency_code",
    )

    # Validate captures.
    captures_by_id = {}
    total_captured = Decimal("0")

    for event in capture_events:
        payload = _get_payload(event)

        if payload.get("capture_status") != "COMPLETED":
            raise ValueError(
                "Capture status must be COMPLETED."
            )

        if payload.get("authorization_id") != authorization_id:
            raise ValueError(
                "Capture references a different authorization."
            )

        capture_id = _validate_reference(
            payload.get("capture_id"),
            "capture_id",
        )

        if capture_id in captures_by_id:
            raise ValueError("Duplicate capture_id detected.")

        amount = _parse_amount(
            payload.get("capture_amount"),
            "capture_amount",
        )

        currency = _validate_currency(
            payload.get("currency_code"),
            "currency_code",
        )

        if currency != authorization_currency:
            raise ValueError(
                "Currencies do not reconcile across lifecycle stages."
            )

        captures_by_id[capture_id] = {
            "amount": amount,
            "currency": currency,
        }

        total_captured += amount

    if total_captured > authorized_amount:
        raise ValueError(
            "Total captured amount exceeds the authorized amount."
        )

    # Validate clearings: exactly one per capture.
    clearings_by_id = {}
    cleared_capture_ids = set()
    total_cleared = Decimal("0")

    for event in clearing_events:
        payload = _get_payload(event)

        if payload.get("clearing_status") != "ACCEPTED":
            raise ValueError(
                "Clearing status must be ACCEPTED."
            )

        clearing_id = _validate_reference(
            payload.get("clearing_id"),
            "clearing_id",
        )

        capture_id = _validate_reference(
            payload.get("capture_id"),
            "capture_id",
        )

        if clearing_id in clearings_by_id:
            raise ValueError("Duplicate clearing_id detected.")

        if capture_id not in captures_by_id:
            raise ValueError(
                "Clearing references an unknown capture."
            )

        if capture_id in cleared_capture_ids:
            raise ValueError(
                "A capture cannot have multiple clearing records."
            )

        amount = _parse_amount(
            payload.get("clearing_amount"),
            "clearing_amount",
        )

        currency = _validate_currency(
            payload.get("currency_code"),
            "currency_code",
        )

        capture = captures_by_id[capture_id]

        if amount != capture["amount"]:
            raise ValueError(
                "Financial amounts do not reconcile across lifecycle stages."
            )

        if currency != capture["currency"]:
            raise ValueError(
                "Currencies do not reconcile across lifecycle stages."
            )

        clearings_by_id[clearing_id] = {
            "capture_id": capture_id,
            "amount": amount,
            "currency": currency,
        }

        cleared_capture_ids.add(capture_id)
        total_cleared += amount

    if cleared_capture_ids != set(captures_by_id):
        raise ValueError(
            "Invalid payment lifecycle: one or more captures "
            "are missing clearing records."
        )

    if total_cleared != total_captured:
        raise ValueError(
            "Financial amounts do not reconcile across lifecycle stages."
        )

    # Validate settlements: exactly one per clearing.
    settled_clearing_ids = set()
    settlement_ids = set()
    total_settled = Decimal("0")

    for event in settlement_events:
        payload = _get_payload(event)

        if payload.get("settlement_status") != "COMPLETED":
            raise ValueError(
                "Settlement status must be COMPLETED."
            )

        settlement_id = _validate_reference(
            payload.get("settlement_id"),
            "settlement_id",
        )

        clearing_id = _validate_reference(
            payload.get("clearing_id"),
            "clearing_id",
        )

        if settlement_id in settlement_ids:
            raise ValueError("Duplicate settlement_id detected.")

        if clearing_id not in clearings_by_id:
            raise ValueError(
                "Settlement references an unknown clearing record."
            )

        if clearing_id in settled_clearing_ids:
            raise ValueError(
                "A clearing record cannot have multiple settlements."
            )

        amount = _parse_amount(
            payload.get("settlement_amount"),
            "settlement_amount",
        )

        currency = _validate_currency(
            payload.get("settlement_currency"),
            "settlement_currency",
        )

        clearing = clearings_by_id[clearing_id]

        if amount != clearing["amount"]:
            raise ValueError(
                "Financial amounts do not reconcile across lifecycle stages."
            )

        if currency != clearing["currency"]:
            raise ValueError(
                "Currencies do not reconcile across lifecycle stages."
            )

        settlement_timestamp = _parse_timestamp(
            payload.get("settlement_timestamp"),
            "settlement_timestamp",
        )

        event_timestamp = _parse_timestamp(
            event.get("event_timestamp"),
            "event_timestamp",
        )

        if settlement_timestamp != event_timestamp:
            raise ValueError(
                "Settlement payload timestamp must match "
                "its event timestamp."
            )

        settlement_ids.add(settlement_id)
        settled_clearing_ids.add(clearing_id)
        total_settled += amount

    if settled_clearing_ids != set(clearings_by_id):
        raise ValueError(
            "Invalid payment lifecycle: one or more clearing "
            "records are missing settlements."
        )

    if total_settled != total_cleared:
        raise ValueError(
            "Financial amounts do not reconcile across lifecycle stages."
        )

    return {
        "transaction_id": authorization["transaction_id"],
        "correlation_id": authorization["correlation_id"],
        "outcome": "SETTLED",
        "event_count": len(all_ordered),
        "amount": str(total_settled),
        "currency": authorization_currency,
        "reconciled": True,
    }
