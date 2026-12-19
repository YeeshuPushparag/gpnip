
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, ValidationError

from simulation.authorization.engine import authorize_transaction


SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "schemas"
    / "events"
    / "payment-event.schema.json"
)


@pytest.fixture(scope="module")
def event_validator():
    with SCHEMA_PATH.open("r", encoding="utf-8") as file:
        schema = json.load(file)

    Draft202012Validator.check_schema(schema)

    return Draft202012Validator(schema)


def make_transaction(
    transaction_id="txn-integration-001",
    amount_minor=12500,
):
    return {
        "transaction_id": transaction_id,
        "transaction_status": "PENDING_AUTHORIZATION",
        "amount_minor": amount_minor,
        "currency_code": "USD",
        "currency_exponent": 2,
        "is_cross_border": False,
        "issuer_id": "iss-001",
        "transaction_timestamp": "2026-12-19T10:00:00+00:00",
    }


def test_approved_authorization_matches_event_schema(event_validator):
    event = authorize_transaction(make_transaction())

    assert event["event_type"] == "AUTHORIZATION_APPROVED"
    assert event["payload"]["authorization_status"] == "APPROVED"

    event_validator.validate(event)


def test_declined_authorization_matches_event_schema(event_validator):
    transaction = make_transaction(
        transaction_id="txn-integration-002",
        amount_minor=6_000_000,
    )

    event = authorize_transaction(transaction)

    assert event["event_type"] == "AUTHORIZATION_DECLINED"
    assert event["payload"]["authorization_status"] == "DECLINED"

    event_validator.validate(event)


def test_schema_rejects_invalid_event_type(event_validator):
    event = authorize_transaction(
        make_transaction(transaction_id="txn-integration-003")
    )

    event["event_type"] = "INVALID_EVENT_TYPE"

    with pytest.raises(ValidationError):
        event_validator.validate(event)
