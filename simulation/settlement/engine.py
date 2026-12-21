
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


def _validate_clearing(clearing_event: dict) -> dict:
    if not isinstance(clearing_event, dict):
        raise ValueError("Each clearing event must be a dictionary.")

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

    missing = required_envelope_fields - clearing_event.keys()
    if missing:
        raise ValueError(
            f"Clearing event is missing fields: {sorted(missing)}"
        )

    if clearing_event["event_type"] != "CLEARING_ACCEPTED":
        raise ValueError("Only accepted clearing events can be settled.")

    sequence = clearing_event["event_sequence"]
    if (
        isinstance(sequence, bool)
        or not isinstance(sequence, int)
        or sequence < 1
    ):
        raise ValueError(
            "Clearing event_sequence must be a positive integer."
        )

    payload = clearing_event["payload"]
    if not isinstance(payload, dict):
        raise ValueError("Clearing event payload must be a dictionary.")

    required_payload_fields = {
        "clearing_id",
        "capture_id",
        "clearing_amount",
        "currency_code",
        "clearing_status",
    }

    missing = required_payload_fields - payload.keys()
    if missing:
        raise ValueError(
            f"Clearing payload is missing fields: {sorted(missing)}"
        )

    if payload["clearing_status"] != "ACCEPTED":
        raise ValueError(
            "Only accepted clearing events can be settled; "
            "clearing_status must be ACCEPTED."
        )

    for field in ("clearing_id", "capture_id"):
        if not isinstance(payload[field], str) or not payload[field]:
            raise ValueError(f"{field} must be a non-empty string.")

    currency = payload["currency_code"]
    if (
        not isinstance(currency, str)
        or len(currency) != 3
        or not currency.isalpha()
        or currency != currency.upper()
    ):
        raise ValueError("Invalid currency_code.")

    amount = _parse_amount(
        payload["clearing_amount"],
        "clearing_amount",
    )

    timestamp = _parse_timestamp(
        clearing_event["event_timestamp"],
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
            not isinstance(clearing_event[field], str)
            or not clearing_event[field]
        ):
            raise ValueError(
                f"{field} must be a non-empty string."
            )

    return {
        "event": clearing_event,
        "payload": payload,
        "amount": amount,
        "timestamp": timestamp,
        "sequence": sequence,
    }


def settle_clearings(
    clearing_events: list[dict],
    delay: timedelta = timedelta(0),
) -> list[dict]:
    """
    Create one SETTLEMENT_COMPLETED event for each accepted clearing.

    ``delay`` is the time between the last clearing and settlement.

    All clearing events must belong to the same transaction.
    Their sequence numbers must be contiguous and supplied in order.
    """
    if not isinstance(clearing_events, list) or not clearing_events:
        raise ValueError(
            "clearing_events must be a non-empty list."
        )

    if not isinstance(delay, timedelta):
        raise ValueError("delay must be a timedelta.")

    if delay < timedelta(0):
        raise ValueError("delay cannot be negative.")

    clearings = [
        _validate_clearing(event)
        for event in clearing_events
    ]

    transaction_ids = {
        item["event"]["transaction_id"] for item in clearings
    }
    correlation_ids = {
        item["event"]["correlation_id"] for item in clearings
    }
    schema_versions = {
        item["event"]["schema_version"] for item in clearings
    }
    currencies = {
        item["payload"]["currency_code"] for item in clearings
    }

    clearing_ids = [
        item["payload"]["clearing_id"] for item in clearings
    ]

    if len(transaction_ids) != 1:
        raise ValueError(
            "All clearings must belong to the same transaction."
        )

    if len(correlation_ids) != 1:
        raise ValueError(
            "All clearings must have the same correlation_id."
        )

    if len(schema_versions) != 1:
        raise ValueError(
            "All clearings must use the same schema_version."
        )

    if len(currencies) != 1:
        raise ValueError(
            "All clearings must use the same currency."
        )

    if len(clearing_ids) != len(set(clearing_ids)):
        raise ValueError(
            "Duplicate clearing_id values are not allowed."
        )

    sequences = [item["sequence"] for item in clearings]
    expected_sequences = list(
        range(sequences[0], sequences[0] + len(sequences))
    )

    if sequences != expected_sequences:
        raise ValueError(
            "Clearing events must be supplied in contiguous "
            "event-sequence order."
        )

    timestamps = [item["timestamp"] for item in clearings]
    if timestamps != sorted(timestamps):
        raise ValueError(
            "Clearing timestamps must be in chronological order."
        )

    transaction_id = next(iter(transaction_ids))
    correlation_id = next(iter(correlation_ids))
    schema_version = next(iter(schema_versions))
    currency_code = next(iter(currencies))

    last_sequence = sequences[-1]
    last_timestamp = timestamps[-1]

    settlement_events = []

    for index, clearing in enumerate(clearings, start=1):
        clearing_payload = clearing["payload"]

        settlement_id = (
            f"settlement-{clearing_payload['clearing_id']}"
        )

        event_id = str(
            uuid5(
                NAMESPACE_URL,
                f"gpnip:settlement:{settlement_id}",
            )
        )

        settlement_timestamp = (
            last_timestamp + delay + timedelta(milliseconds=index)
        )

        formatted_timestamp = _format_timestamp(
            settlement_timestamp
        )

        settlement_events.append(
            {
                "event_id": event_id,
                "transaction_id": transaction_id,
                "correlation_id": correlation_id,
                "event_type": "SETTLEMENT_COMPLETED",
                "event_timestamp": formatted_timestamp,
                "event_sequence": last_sequence + index,
                "schema_version": schema_version,
                "source_system": "settlement_service",
                "payload": {
                    "settlement_id": settlement_id,
                    "clearing_id": clearing_payload["clearing_id"],
                    "settlement_amount": str(clearing["amount"]),
                    "settlement_currency": currency_code,
                    "settlement_status": "COMPLETED",
                    "settlement_timestamp": formatted_timestamp,
                },
            }
        )

    return settlement_events


def settle_clearing(
    clearing_event: dict,
    delay: timedelta = timedelta(0),
) -> dict:
    """
    Backward-compatible API for settling a single clearing event.
    """
    return settle_clearings([clearing_event], delay=delay)[0]
