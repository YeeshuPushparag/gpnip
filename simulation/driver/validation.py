"""Check a finished run before anything is written.

A run is rejected, not written, if any event breaks the contract or the
lifecycle rules. Checks:

  * every event matches the JSON schema
  * event ids are unique
  * every transaction's events form a valid lifecycle
  * every captured or declined purchase reconciles; approved purchases that
    were never captured are counted as AUTHORIZED_NOT_CAPTURED
  * every linked transaction (refund, reversal, dispute, fraud signal) points to
    a purchase in the run and shares its correlation id
"""
import json
from collections import defaultdict
from pathlib import Path

from jsonschema import Draft202012Validator

from simulation.transactions.event_types import (
    LINKED_TRANSACTION_TYPES,
    PAYMENT_LIFECYCLE_TYPES,
)
from simulation.transactions.lifecycle import validate_transaction_lifecycle
from simulation.transactions.reconciliation import reconcile_payment_lifecycle

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "schemas" / "events" / "payment-event.schema.json"
)


# With sampling, the first events of every type are always checked.
ALWAYS_CHECKED_PER_TYPE = 50


def validate_run(events: list[dict], schema_sample_rate: float = 1.0) -> dict:
    """
    Raise ValueError on the first problem; otherwise return counts.

    schema_sample_rate:
        Share of events checked against the JSON schema. 1.0 checks every
        event. A smaller value checks the first 50 events of each type plus
        every Nth event after that (deterministic), because schema checking
        takes about 98% of the time on large runs. Lifecycle, reconciliation
        and linkage checks always cover every event.
    """
    if (
        isinstance(schema_sample_rate, bool)
        or not isinstance(schema_sample_rate, (int, float))
        or not 0 < schema_sample_rate <= 1
    ):
        raise ValueError("schema_sample_rate must be above 0 and at most 1.")

    step = max(1, round(1 / schema_sample_rate))
    schema_checked = 0
    per_type: dict = {}

    root = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validators = {}

    seen_ids = set()

    for index, event in enumerate(events):
        event_type = event.get("event_type")

        seen_of_type = per_type.get(event_type, 0)
        per_type[event_type] = seen_of_type + 1

        # Identity checks cover every event; only the schema check is sampled.
        if event.get("event_id") in seen_ids:
            raise ValueError(f"Duplicate event_id {event['event_id']}.")

        seen_ids.add(event.get("event_id"))

        if seen_of_type >= ALWAYS_CHECKED_PER_TYPE and index % step:
            continue

        schema_checked += 1

        # Check the event against its own type's definition, which is what
        # the schema's top-level oneOf would select, without trying all of them.
        if event_type not in validators:
            if event_type not in root["$defs"]:
                raise ValueError(
                    f"Event {event.get('event_id')} has an unknown "
                    f"event_type {event_type!r}."
                )

            validators[event_type] = Draft202012Validator({
                "$schema": root["$schema"],
                "$ref": f"#/$defs/{event_type}",
                "$defs": root["$defs"],
            })

        errors = list(validators[event_type].iter_errors(event))

        if errors:
            raise ValueError(
                f"Event {event.get('event_id')} breaks the schema: "
                f"{errors[0].message}"
            )

    by_transaction = defaultdict(list)

    for event in events:
        by_transaction[event["transaction_id"]].append(event)

    purchases = {}
    outcomes = defaultdict(int)

    for transaction_id, group in by_transaction.items():
        validate_transaction_lifecycle(group)

        if group[0]["event_type"] in PAYMENT_LIFECYCLE_TYPES:
            purchases[transaction_id] = group

            types = {e["event_type"] for e in group}

            if (
                "CAPTURE_COMPLETED" in types
                or "AUTHORIZATION_DECLINED" in types
            ):
                outcomes[reconcile_payment_lifecycle(group)["outcome"]] += 1
            else:
                # Reconciliation needs a capture. An approved payment that was
                # never captured has only been checked by the lifecycle rules.
                outcomes["AUTHORIZED_NOT_CAPTURED"] += 1

    linked = 0

    for transaction_id, group in by_transaction.items():
        if group[0]["event_type"] not in LINKED_TRANSACTION_TYPES:
            continue

        original_id = group[0]["payload"]["original_transaction_id"]
        original = purchases.get(original_id)

        if original is None:
            raise ValueError(
                f"{transaction_id} refers to {original_id}, which is not a "
                "purchase in this run."
            )

        for event in group:
            if event["correlation_id"] != original[0]["correlation_id"]:
                raise ValueError(
                    f"{transaction_id} does not share its purchase's "
                    "correlation_id."
                )

        linked += 1

    return {
        "events": len(events),
        "schema_checked": schema_checked,
        "transactions": len(by_transaction),
        "purchases": len(purchases),
        "linked_transactions": linked,
        "purchase_outcomes": dict(sorted(outcomes.items())),
    }
