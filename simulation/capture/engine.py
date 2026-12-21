
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid5

from simulation.reversals.engine import reversed_amount_for_authorization


def _parse_timestamp(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Timestamp must be a string.")

    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Invalid timestamp.") from exc

    if timestamp.tzinfo is None:
        raise ValueError("Timestamp must include a timezone.")

    return timestamp


def _next_timestamp(
    value: str,
    delay: timedelta = timedelta(0),
) -> str:
    return (
        _parse_timestamp(value) + delay + timedelta(milliseconds=1)
    ).isoformat()


def _parse_amount(value: str, field_name: str) -> Decimal:
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(
            f"{field_name} must be a valid decimal amount."
        ) from exc

    if not amount.is_finite() or amount <= 0:
        raise ValueError(
            f"{field_name} must be positive and finite."
        )

    return amount


def capture_transaction(
    transaction: dict,
    authorization_event: dict,
    capture_amount_minor: int | None = None,
    previous_capture_events: list[dict] | None = None,
    delay: timedelta = timedelta(0),
    reversal_events: list[dict] | None = None,
) -> dict:
    """
    Capture part or all of an approved transaction.

    ``reversal_events`` are reversals already made against this authorization.
    Their amount has been released and can no longer be captured.

    ``delay`` is the time between the previous event (the authorization, or
    the previous capture) and this capture. It defaults to none, which keeps
    the event one millisecond after its predecessor.

    Multiple captures are supported against one authorization.
    The cumulative capture amount cannot exceed the authorized amount.

    Pass previously generated capture events when generating subsequent
    captures. Repeating the same call with the same inputs produces the
    same event.
    """

    if not isinstance(delay, timedelta):
        raise ValueError("delay must be a timedelta.")

    if delay < timedelta(0):
        raise ValueError("delay cannot be negative.")

    required_transaction_fields = {
        "transaction_id",
        "amount_minor",
        "currency_code",
        "currency_exponent",
        "transaction_timestamp",
    }

    missing = required_transaction_fields - transaction.keys()
    if missing:
        raise ValueError(
            f"Transaction is missing fields: {sorted(missing)}"
        )

    if authorization_event.get("event_type") != "AUTHORIZATION_APPROVED":
        raise ValueError("Only approved authorizations can be captured.")

    if authorization_event.get("transaction_id") != transaction["transaction_id"]:
        raise ValueError(
            "Authorization event does not belong to this transaction."
        )

    payload = authorization_event.get("payload")
    if not isinstance(payload, dict):
        raise ValueError("Authorization payload must be an object.")

    if payload.get("authorization_status") != "APPROVED":
        raise ValueError("Authorization status must be APPROVED.")

    authorization_id = payload.get("authorization_id")
    if not isinstance(authorization_id, str) or not authorization_id:
        raise ValueError("Authorization event has an invalid authorization_id.")

    amount_minor = transaction["amount_minor"]
    exponent = transaction["currency_exponent"]

    if (
        isinstance(amount_minor, bool)
        or not isinstance(amount_minor, int)
        or amount_minor <= 0
    ):
        raise ValueError("amount_minor must be a positive integer.")

    if (
        isinstance(exponent, bool)
        or not isinstance(exponent, int)
        or exponent < 0
        or exponent > 6
    ):
        raise ValueError("currency_exponent must be an integer from 0 to 6.")

    currency_code = transaction["currency_code"]

    if payload.get("currency_code") != currency_code:
        raise ValueError(
            "Transaction and authorization currencies do not match."
        )

    if payload.get("requested_amount") is None:
        raise ValueError("Authorization event has no requested_amount.")

    authorized_amount = _parse_amount(
        payload["requested_amount"],
        "requested_amount",
    )

    transaction_amount = Decimal(amount_minor).scaleb(-exponent)

    if transaction_amount != authorized_amount:
        raise ValueError(
            "Transaction amount does not match the authorized amount."
        )

    authorization_sequence = authorization_event.get("event_sequence")

    if (
        isinstance(authorization_sequence, bool)
        or not isinstance(authorization_sequence, int)
        or authorization_sequence < 1
    ):
        raise ValueError(
            "Authorization event sequence must be a positive integer."
        )

    previous_capture_events = previous_capture_events or []

    if not isinstance(previous_capture_events, list):
        raise ValueError("previous_capture_events must be a list.")

    previous_amount = Decimal("0")
    previous_sequences = []
    previous_ids = set()
    previous_timestamps = []

    for previous_event in previous_capture_events:
        if not isinstance(previous_event, dict):
            raise ValueError("Every previous capture must be an event object.")

        if previous_event.get("event_type") != "CAPTURE_COMPLETED":
            raise ValueError("Previous events must be completed captures.")

        if previous_event.get("transaction_id") != transaction["transaction_id"]:
            raise ValueError("Previous capture belongs to another transaction.")

        if previous_event.get("correlation_id") != authorization_event.get(
            "correlation_id"
        ):
            raise ValueError("Previous capture has a different correlation_id.")

        previous_payload = previous_event.get("payload")

        if not isinstance(previous_payload, dict):
            raise ValueError("Previous capture payload must be an object.")

        if previous_payload.get("authorization_id") != authorization_id:
            raise ValueError("Previous capture references another authorization.")

        if previous_payload.get("capture_status") != "COMPLETED":
            raise ValueError("Previous capture must be COMPLETED.")

        if previous_payload.get("currency_code") != currency_code:
            raise ValueError("Previous capture currency does not match.")

        previous_amount += _parse_amount(
            previous_payload.get("capture_amount"),
            "previous capture_amount",
        )

        previous_sequences.append(previous_event.get("event_sequence"))
        previous_ids.add(previous_payload.get("capture_id"))
        previous_timestamps.append(
            _parse_timestamp(previous_event.get("event_timestamp"))
        )

    if len(previous_ids) != len(previous_capture_events):
        raise ValueError("Duplicate previous capture_id detected.")

    expected_sequences = list(
        range(
            authorization_sequence + 1,
            authorization_sequence + 1 + len(previous_capture_events),
        )
    )

    if sorted(previous_sequences) != expected_sequences:
        raise ValueError("Previous capture event sequences are invalid.")

    if previous_timestamps and previous_timestamps != sorted(previous_timestamps):
        raise ValueError("Previous capture timestamps must increase.")

    remaining_amount = (
        authorized_amount
        - previous_amount
        - reversed_amount_for_authorization(
            reversal_events,
            transaction["transaction_id"],
            authorization_id,
            currency_code,
        )
    )

    if remaining_amount <= 0:
        raise ValueError("Authorization has no remaining amount to capture.")

    remaining_minor_decimal = remaining_amount.scaleb(exponent)

    if remaining_minor_decimal != remaining_minor_decimal.to_integral_value():
        raise ValueError("Remaining amount cannot be represented in minor units.")

    remaining_minor = int(remaining_minor_decimal)

    if capture_amount_minor is None:
        capture_amount_minor = remaining_minor

    if (
        isinstance(capture_amount_minor, bool)
        or not isinstance(capture_amount_minor, int)
        or capture_amount_minor <= 0
    ):
        raise ValueError("capture_amount_minor must be a positive integer.")

    if capture_amount_minor > remaining_minor:
        raise ValueError(
            "Capture amount exceeds the remaining authorized amount."
        )

    capture_amount = Decimal(capture_amount_minor).scaleb(-exponent)

    capture_number = len(previous_capture_events) + 1
    event_sequence = authorization_sequence + capture_number

    if previous_capture_events:
        latest_previous = max(
            previous_capture_events,
            key=lambda event: event["event_sequence"],
        )
        base_timestamp = latest_previous["event_timestamp"]
    else:
        base_timestamp = authorization_event["event_timestamp"]

    capture_timestamp = _next_timestamp(base_timestamp, delay)

    transaction_id = transaction["transaction_id"]

    capture_id = (
        f"capture-{transaction_id}"
        if capture_number == 1
        else f"capture-{transaction_id}-{capture_number:03d}"
    )

    event_id = str(
        uuid5(
            NAMESPACE_URL,
            f"gpnip:capture:{transaction_id}:{authorization_id}:{capture_number}",
        )
    )

    return {
        "event_id": event_id,
        "transaction_id": transaction_id,
        "correlation_id": authorization_event["correlation_id"],
        "event_type": "CAPTURE_COMPLETED",
        "event_timestamp": capture_timestamp,
        "event_sequence": event_sequence,
        "schema_version": authorization_event.get("schema_version", "1.0"),
        "source_system": "capture_service",
        "payload": {
            "capture_id": capture_id,
            "authorization_id": authorization_id,
            "capture_amount": f"{capture_amount:.{exponent}f}",
            "currency_code": currency_code,
            "capture_status": "COMPLETED",
        },
    }
