
import pytest


@pytest.fixture
def transaction():
    return {
        "transaction_id": "txn-capture-001",
        "amount_minor": 12550,
        "currency_code": "USD",
        "currency_exponent": 2,
        "transaction_timestamp": "2026-12-01T10:00:00+00:00",
    }


@pytest.fixture
def authorization_event():
    return {
        "event_id": "auth-event-001",
        "transaction_id": "txn-capture-001",
        "correlation_id": "corr-txn-capture-001",
        "event_type": "AUTHORIZATION_APPROVED",
        "event_timestamp": "2026-12-01T10:00:00.001000+00:00",
        "event_sequence": 1,
        "schema_version": "1.0",
        "source_system": "payment_switch",
        "payload": {
            "authorization_id": "auth-txn-capture-001",
            "authorization_status": "APPROVED",
            "requested_amount": "125.50",
            "currency_code": "USD",
            "response_code": "00",
            "issuer_id": "iss-001",
        },
    }
