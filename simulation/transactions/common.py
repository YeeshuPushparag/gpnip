"""Small validation and formatting helpers shared by the payment engines."""
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation


def parse_timestamp(value, field_name: str) -> datetime:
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


def parse_amount(value, field_name: str) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(
            f"{field_name} must be a valid decimal amount."
        ) from exc

    if not amount.is_finite() or amount <= 0:
        raise ValueError(f"{field_name} must be positive.")

    return amount


def validate_currency(value, field_name: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 3
        or not value.isalpha()
        or value != value.upper()
    ):
        raise ValueError(f"{field_name} must be a valid currency code.")

    return value


def exponent_of(amount_text) -> int:
    """Number of decimal places an amount string was formatted with."""
    exponent = Decimal(str(amount_text)).as_tuple().exponent
    return max(0, -int(exponent))


def format_amount(amount: Decimal, exponent: int) -> str:
    return f"{amount:.{exponent}f}"


def validate_probability(name: str, value) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not 0.0 <= value <= 1.0
    ):
        raise ValueError(f"{name} must be between 0 and 1.")


def validate_delay(value, name: str) -> None:
    if not isinstance(value, timedelta):
        raise ValueError(f"{name} must be a timedelta.")

    if value < timedelta(0):
        raise ValueError(f"{name} cannot be negative.")
