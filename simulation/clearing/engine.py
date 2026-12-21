
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid5


def _parse_timestamp(value: str, field_name: str) -> datetime:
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


def _format_timestamp(value: datetime) -> str:
    return value.isoformat(timespec="microseconds")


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


def _validate_capture(capture_event: dict) -> dict:
    if not isinstance(capture_event, dict):
        raise ValueError("Each capture event must be a dictionary.")

    required_envelope_fields = {
        "event_id",
        "transaction_id",
        "correlation_id",
        "event_type",
        "event_timestamp",
        "event_sequence",
        "schema_version",
        "source_system",
        "payload",
    }

    missing = required_envelope_fields - capture_event.keys()
    if missing:
        raise ValueError(
            f"Capture event is missing fields: {sorted(missing)}"
        )

    if capture_event["event_type"] != "CAPTURE_COMPLETED":
        raise ValueError("Only completed captures can be cleared.")

    sequence = capture_event["event_sequence"]
    if (
        isinstance(sequence, bool)
        or not isinstance(sequence, int)
        or sequence < 1
    ):
        raise ValueError(
            "Capture event_sequence must be a positive integer."
        )

    payload = capture_event["payload"]
    if not isinstance(payload, dict):
        raise ValueError("Capture event payload must be a dictionary.")

    required_payload_fields = {
        "capture_id",
        "authorization_id",
        "capture_amount",
        "currency_code",
        "capture_status",
    }

    missing = required_payload_fields - payload.keys()
    if missing:
        raise ValueError(
            f"Capture payload is missing fields: {sorted(missing)}"
        )

    if payload["capture_status"] != "COMPLETED":
        raise ValueError(
            "Only completed captures can be cleared; "
            "capture_status must be COMPLETED."
        )

    if (
        not isinstance(payload["capture_id"], str)
        or not payload["capture_id"]
    ):
        raise ValueError("capture_id must be a non-empty string.")

    if (
        not isinstance(payload["authorization_id"], str)
        or not payload["authorization_id"]
    ):
        raise ValueError("authorization_id must be a non-empty string.")

    currency = payload["currency_code"]
    if (
        not isinstance(currency, str)
        or len(currency) != 3
        or not currency.isalpha()
        or currency != currency.upper()
    ):
        raise ValueError("Invalid currency_code.")

    amount = _parse_amount(
        payload["capture_amount"],
        "capture_amount",
    )

    timestamp = _parse_timestamp(
        capture_event["event_timestamp"],
        "event_timestamp",
    )

    for field in (
        "transaction_id",
        "correlation_id",
        "schema_version",
        "event_id",
        "source_system",
    ):
        if (
            not isinstance(capture_event[field], str)
            or not capture_event[field]
        ):
            raise ValueError(
                f"{field} must be a non-empty string."
            )

    return {
        "event": capture_event,
        "payload": payload,
        "amount": amount,
        "timestamp": timestamp,
        "sequence": sequence,
    }


def clear_captures(
    capture_events: list[dict],
    delay: timedelta = timedelta(0),
) -> list[dict]:
    """
    Create one CLEARING_ACCEPTED event for each completed capture.

    ``delay`` is the time between the last capture and clearing.

    All captures must belong to the same transaction and authorization.
    Capture events must be supplied in contiguous event-sequence order.
    """
    if not isinstance(capture_events, list) or not capture_events:
        raise ValueError(
            "capture_events must be a non-empty list."
        )

    if not isinstance(delay, timedelta):
        raise ValueError("delay must be a timedelta.")

    if delay < timedelta(0):
        raise ValueError("delay cannot be negative.")

    captures = [
        _validate_capture(event)
        for event in capture_events
    ]

    transaction_ids = {
        item["event"]["transaction_id"] for item in captures
    }
    correlation_ids = {
        item["event"]["correlation_id"] for item in captures
    }
    schema_versions = {
        item["event"]["schema_version"] for item in captures
    }
    authorization_ids = {
        item["payload"]["authorization_id"] for item in captures
    }
    currencies = {
        item["payload"]["currency_code"] for item in captures
    }
    capture_ids = [
        item["payload"]["capture_id"] for item in captures
    ]

    if len(transaction_ids) != 1:
        raise ValueError(
            "All captures must belong to the same transaction."
        )

    if len(correlation_ids) != 1:
        raise ValueError(
            "All captures must have the same correlation_id."
        )

    if len(schema_versions) != 1:
        raise ValueError(
            "All captures must use the same schema_version."
        )

    if len(authorization_ids) != 1:
        raise ValueError(
            "All captures must belong to the same authorization."
        )

    if len(currencies) != 1:
        raise ValueError(
            "All captures must use the same currency."
        )

    if len(capture_ids) != len(set(capture_ids)):
        raise ValueError(
            "Duplicate capture_id values are not allowed."
        )

    sequences = [item["sequence"] for item in captures]
    expected_sequences = list(
        range(sequences[0], sequences[0] + len(sequences))
    )

    if sequences != expected_sequences:
        raise ValueError(
            "Capture events must be supplied in contiguous "
            "event-sequence order."
        )

    timestamps = [item["timestamp"] for item in captures]
    if timestamps != sorted(timestamps):
        raise ValueError(
            "Capture timestamps must be in chronological order."
        )

    transaction_id = next(iter(transaction_ids))
    correlation_id = next(iter(correlation_ids))
    schema_version = next(iter(schema_versions))
    currency_code = next(iter(currencies))

    last_sequence = sequences[-1]
    last_timestamp = timestamps[-1]

    clearing_events = []

    for index, capture in enumerate(captures, start=1):
        capture_payload = capture["payload"]

        clearing_id = f"clearing-{capture_payload['capture_id']}"

        event_id = str(
            uuid5(
                NAMESPACE_URL,
                f"gpnip:clearing:{clearing_id}",
            )
        )

        clearing_timestamp = (
            last_timestamp + delay + timedelta(milliseconds=index)
        )

        clearing_events.append(
            {
                "event_id": event_id,
                "transaction_id": transaction_id,
                "correlation_id": correlation_id,
                "event_type": "CLEARING_ACCEPTED",
                "event_timestamp": _format_timestamp(
                    clearing_timestamp
                ),
                "event_sequence": last_sequence + index,
                "schema_version": schema_version,
                "source_system": "clearing_service",
                "payload": {
                    "clearing_id": clearing_id,
                    "capture_id": capture_payload["capture_id"],
                    "clearing_amount": str(capture["amount"]),
                    "currency_code": currency_code,
                    "clearing_status": "ACCEPTED",
                },
            }
        )

    return clearing_events


def clear_capture(
    capture_event: dict,
    delay: timedelta = timedelta(0),
) -> dict:
    """Backward-compatible single-capture clearing API."""
    return clear_captures([capture_event], delay=delay)[0]
