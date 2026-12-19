
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from simulation.capture.engine import capture_transaction


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "schemas" / "events" / "payment-event.schema.json"


def test_approved_transaction_is_captured(
    transaction,
    authorization_event,
):
    event = capture_transaction(transaction, authorization_event)

    assert event["event_type"] == "CAPTURE_COMPLETED"
    assert event["transaction_id"] == transaction["transaction_id"]
    assert event["event_sequence"] == 2
    assert event["payload"]["authorization_id"] == "auth-txn-capture-001"
    assert event["payload"]["capture_amount"] == "125.50"
    assert event["payload"]["currency_code"] == "USD"
    assert event["payload"]["capture_status"] == "COMPLETED"


def test_capture_event_matches_schema(transaction, authorization_event):
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)

    event = capture_transaction(transaction, authorization_event)

    errors = list(validator.iter_errors(event))
    assert not errors, "\n".join(
        f"{error.json_path}: {error.message}"
        for error in errors
    )


def test_declined_authorization_cannot_be_captured(
    transaction,
    authorization_event,
):
    authorization_event["event_type"] = "AUTHORIZATION_DECLINED"
    authorization_event["payload"]["authorization_status"] = "DECLINED"

    with pytest.raises(ValueError, match="Only approved authorizations"):
        capture_transaction(transaction, authorization_event)


def test_mismatched_transaction_is_rejected(
    transaction,
    authorization_event,
):
    authorization_event["transaction_id"] = "txn-another-transaction"

    with pytest.raises(ValueError, match="does not belong"):
        capture_transaction(transaction, authorization_event)


def test_amount_mismatch_is_rejected(transaction, authorization_event):
    transaction["amount_minor"] = 15000

    with pytest.raises(ValueError, match="does not match"):
        capture_transaction(transaction, authorization_event)


def test_currency_mismatch_is_rejected(transaction, authorization_event):
    transaction["currency_code"] = "EUR"

    with pytest.raises(ValueError, match="currencies do not match"):
        capture_transaction(transaction, authorization_event)


def test_capture_event_is_deterministic(transaction, authorization_event):
    first = capture_transaction(transaction, authorization_event)
    second = capture_transaction(transaction, authorization_event)

    assert first == second


def test_partial_capture_is_supported(transaction, authorization_event):
    event = capture_transaction(
        transaction,
        authorization_event,
        capture_amount_minor=3000,
    )

    assert event["payload"]["capture_amount"] == "30.00"
    assert event["event_sequence"] == 2


def test_multiple_captures_cannot_exceed_authorization(
    transaction,
    authorization_event,
):
    first = capture_transaction(
        transaction,
        authorization_event,
        capture_amount_minor=3000,
    )

    second = capture_transaction(
        transaction,
        authorization_event,
        capture_amount_minor=4000,
        previous_capture_events=[first],
    )

    third = capture_transaction(
        transaction,
        authorization_event,
        previous_capture_events=[first, second],
    )

    assert first["payload"]["capture_amount"] == "30.00"
    assert second["payload"]["capture_amount"] == "40.00"
    assert third["payload"]["capture_amount"] == "55.50"

    assert [
        first["event_sequence"],
        second["event_sequence"],
        third["event_sequence"],
    ] == [2, 3, 4]

    capture_ids = {
        first["payload"]["capture_id"],
        second["payload"]["capture_id"],
        third["payload"]["capture_id"],
    }

    assert len(capture_ids) == 3


def test_capture_cannot_exceed_remaining_authorization(
    transaction,
    authorization_event,
):
    first = capture_transaction(
        transaction,
        authorization_event,
        capture_amount_minor=10000,
    )

    with pytest.raises(ValueError, match="exceeds the remaining"):
        capture_transaction(
            transaction,
            authorization_event,
            capture_amount_minor=3000,
            previous_capture_events=[first],
        )


def test_capture_defaults_to_remaining_authorized_amount(
    transaction,
    authorization_event,
):
    first = capture_transaction(
        transaction,
        authorization_event,
        capture_amount_minor=5000,
    )

    second = capture_transaction(
        transaction,
        authorization_event,
        previous_capture_events=[first],
    )

    assert first["payload"]["capture_amount"] == "50.00"
    assert second["payload"]["capture_amount"] == "75.50"


def test_capture_rejects_previous_capture_from_another_transaction(
    transaction,
    authorization_event,
):
    first = capture_transaction(
        transaction,
        authorization_event,
        capture_amount_minor=3000,
    )

    first["transaction_id"] = "txn-another-transaction"

    with pytest.raises(ValueError, match="another transaction"):
        capture_transaction(
            transaction,
            authorization_event,
            capture_amount_minor=3000,
            previous_capture_events=[first],
        )


def test_partial_capture_is_reproducible(
    transaction,
    authorization_event,
):
    first = capture_transaction(
        transaction,
        authorization_event,
        capture_amount_minor=3000,
    )

    retry = capture_transaction(
        transaction,
        authorization_event,
        capture_amount_minor=3000,
    )

    assert first == retry
