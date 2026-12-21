import json
from copy import deepcopy
from datetime import timedelta
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from simulation.authorization.engine import authorize_transaction
from simulation.capture.engine import capture_transaction
from simulation.disputes.engine import advance_dispute, open_dispute
from simulation.disputes.states import (
    ALL_STATUSES,
    CHARGEBACK_STATUSES,
    EVENT_TYPE_BY_STATUS,
    FINAL_STATUSES,
    INACTIVE_STATUSES,
    STATUSES_BY_EVENT_TYPE,
    TRANSITIONS,
    VALID_STATUS_SEQUENCES,
)
from simulation.transactions.event_types import (
    ALLOWED_EVENT_TYPES,
    DISPUTE_TYPES,
    LINKED_TRANSACTION_TYPES,
)
from simulation.transactions.lifecycle import validate_transaction_lifecycle
from simulation.transactions.reconciliation import reconcile_payment_lifecycle
from simulation.transactions.timing import (
    NO_DELAY_TIMING,
    STAGES,
    LifecycleTiming,
    sample_delay,
)

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "schemas" / "events" / "payment-event.schema.json"
)

DAY = timedelta(days=1)


@pytest.fixture
def validator():
    return Draft202012Validator(
        json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    )


@pytest.fixture
def payment():
    transaction = {
        "transaction_id": "txn-dispute-schema-001",
        "issuer_id": "iss-001",
        "amount_minor": 12550,
        "currency_code": "USD",
        "currency_exponent": 2,
        "is_cross_border": False,
        "transaction_status": "PENDING_AUTHORIZATION",
        "transaction_timestamp": "2026-12-19T10:00:00+00:00",
    }
    authorization = authorize_transaction(transaction)
    return [authorization, capture_transaction(transaction, authorization)]


@pytest.fixture
def lost_dispute(payment):
    events = open_dispute(payment, 5000)

    for status in (
        "UNDER_REVIEW", "CHARGEBACK_INITIATED", "CHARGEBACK_COMPLETED"
    ):
        events += advance_dispute(events, status, DAY)

    return events


def errors(validator, event):
    return list(validator.iter_errors(event))


# --------------------------- registry and states --------------------------

def test_dispute_event_types_are_registered():
    assert DISPUTE_TYPES == {
        "DISPUTE_OPENED",
        "DISPUTE_UPDATED",
        "CHARGEBACK_INITIATED",
        "CHARGEBACK_COMPLETED",
        "CHARGEBACK_REVERSED",
    }
    assert DISPUTE_TYPES <= ALLOWED_EVENT_TYPES
    assert DISPUTE_TYPES <= LINKED_TRANSACTION_TYPES


def test_state_machine_is_consistent():
    assert set(TRANSITIONS) == ALL_STATUSES
    assert FINAL_STATUSES == {
        "WITHDRAWN", "CHARGEBACK_COMPLETED", "CHARGEBACK_REVERSED"
    }
    assert INACTIVE_STATUSES == {"WITHDRAWN", "CHARGEBACK_REVERSED"}
    assert CHARGEBACK_STATUSES == {
        "CHARGEBACK_INITIATED", "CHARGEBACK_COMPLETED", "CHARGEBACK_REVERSED"
    }

    for status, event_type in EVENT_TYPE_BY_STATUS.items():
        assert status in STATUSES_BY_EVENT_TYPE[event_type]


def test_there_are_ten_legal_status_sequences():
    assert len(VALID_STATUS_SEQUENCES) == 10
    assert all(path[0] == "OPENED" for path in VALID_STATUS_SEQUENCES)
    assert ["OPENED", "CHARGEBACK_COMPLETED"] not in VALID_STATUS_SEQUENCES
    assert [
        "OPENED", "UNDER_REVIEW", "CHARGEBACK_INITIATED", "CHARGEBACK_REVERSED"
    ] in VALID_STATUS_SEQUENCES


# ---------------------------------- schema --------------------------------

def test_every_generated_event_matches_the_schema(lost_dispute, validator):
    for event in lost_dispute:
        assert not errors(validator, event)


def test_chargeback_events_require_a_chargeback_id(lost_dispute, validator):
    chargeback = lost_dispute[2]
    assert not errors(validator, chargeback)

    del chargeback["payload"]["chargeback_id"]
    assert errors(validator, chargeback)


def test_dispute_events_reject_a_chargeback_id(lost_dispute, validator):
    for event in lost_dispute[:2]:
        broken = deepcopy(event)
        broken["payload"]["chargeback_id"] = "cb-x"

        assert errors(validator, broken)


def test_dispute_updated_only_allows_review_and_withdrawal(
    lost_dispute, validator
):
    event = lost_dispute[1]

    for status in ("UNDER_REVIEW", "WITHDRAWN"):
        event["payload"]["dispute_status"] = status
        assert not errors(validator, event)

    for status in ("OPENED", "CHARGEBACK_INITIATED", "BOGUS"):
        event["payload"]["dispute_status"] = status
        assert errors(validator, event)


@pytest.mark.parametrize("index", [0, 2, 3])
def test_status_must_match_event_type(lost_dispute, validator, index):
    event = lost_dispute[index]
    event["payload"]["dispute_status"] = "UNDER_REVIEW"

    assert errors(validator, event)


def test_reason_must_be_known(lost_dispute, validator):
    lost_dispute[0]["payload"]["dispute_reason_code"] = "BECAUSE"

    assert errors(validator, lost_dispute[0])


def test_dispute_requires_schema_version_1_1(lost_dispute, validator):
    lost_dispute[0]["schema_version"] = "1.0"

    assert errors(validator, lost_dispute[0])


def test_dispute_payload_rejects_extra_and_missing_fields(
    lost_dispute, validator
):
    extra = deepcopy(lost_dispute[0])
    extra["payload"]["notes"] = "x"
    assert errors(validator, extra)

    for field in (
        "dispute_id", "original_transaction_id", "dispute_reason_code",
        "disputed_amount", "currency_code", "dispute_status",
    ):
        missing = deepcopy(lost_dispute[0])
        del missing["payload"][field]
        assert errors(validator, missing), field


# --------------------------------- lifecycle ------------------------------

def test_complete_dispute_lifecycle_is_valid_in_any_input_order(lost_dispute):
    validate_transaction_lifecycle(lost_dispute)
    validate_transaction_lifecycle(list(reversed(lost_dispute)))


@pytest.mark.parametrize(
    "indices",
    [
        [1, 2],  # does not start with DISPUTE_OPENED
        [0, 3],  # skips the chargeback initiation
        [0, 2, 2],  # same event type twice
    ],
)
def test_invalid_orders_are_rejected(lost_dispute, indices):
    events = [deepcopy(lost_dispute[i]) for i in indices]

    for sequence, event in enumerate(events, start=1):
        event["event_sequence"] = sequence

    with pytest.raises(ValueError):
        validate_transaction_lifecycle(events)


def test_sequences_must_be_contiguous(lost_dispute):
    lost_dispute[3]["event_sequence"] = 9

    with pytest.raises(ValueError, match="contiguous"):
        validate_transaction_lifecycle(lost_dispute)


def test_events_must_share_one_dispute_id(lost_dispute):
    lost_dispute[1]["payload"]["dispute_id"] = "dsp-other"

    with pytest.raises(ValueError, match="share one dispute_id"):
        validate_transaction_lifecycle(lost_dispute)


def test_chargeback_id_rules_are_enforced(lost_dispute):
    del lost_dispute[3]["payload"]["chargeback_id"]

    with pytest.raises(ValueError, match="chargeback_id"):
        validate_transaction_lifecycle(lost_dispute)


def test_dispute_cannot_reference_itself(lost_dispute):
    for event in lost_dispute:
        event["payload"]["original_transaction_id"] = event["transaction_id"]

    with pytest.raises(ValueError, match="cannot reference itself"):
        validate_transaction_lifecycle(lost_dispute)


def test_payment_lifecycle_rejects_dispute_events(payment, lost_dispute):
    for index, event in enumerate(lost_dispute):
        event["transaction_id"] = payment[0]["transaction_id"]
        event["event_sequence"] = 10 + index

    with pytest.raises(ValueError, match="cannot be part of a payment"):
        validate_transaction_lifecycle([*payment, *lost_dispute])


def test_reconcile_payment_lifecycle_does_not_accept_dispute_events(
    payment, lost_dispute
):
    with pytest.raises(ValueError):
        reconcile_payment_lifecycle([*payment, *lost_dispute])


# ----------------------------------- timing -------------------------------

def test_dispute_stages_have_default_ranges():
    timing = LifecycleTiming()

    for stage in (
        "dispute", "dispute_review", "chargeback", "chargeback_resolution"
    ):
        assert stage in STAGES

        low, high = timing.range_for(stage)
        delay = sample_delay("txn-1", stage, seed=3, timing=timing)

        assert low <= delay <= high


def test_dispute_delays_are_reproducible_and_can_be_switched_off():
    assert sample_delay("txn-1", "dispute", 1) == sample_delay(
        "txn-1", "dispute", 1
    )

    for stage in (
        "dispute", "dispute_review", "chargeback", "chargeback_resolution"
    ):
        assert sample_delay("txn-1", stage, 1, NO_DELAY_TIMING) == timedelta(0)


def test_invalid_dispute_delay_ranges_are_rejected():
    with pytest.raises(ValueError, match="dispute_delay"):
        LifecycleTiming(dispute_delay=(DAY, timedelta(0)))

    with pytest.raises(ValueError, match="chargeback_resolution_delay"):
        LifecycleTiming(chargeback_resolution_delay=(-DAY, DAY))
