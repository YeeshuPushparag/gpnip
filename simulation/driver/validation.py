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


def validate_run(events: list[dict]) -> dict:
    """Raise ValueError on the first problem; otherwise return counts."""
    root = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validators = {}

    seen_ids = set()

    for event in events:
        event_type = event.get("event_type")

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

        if event["event_id"] in seen_ids:
            raise ValueError(f"Duplicate event_id {event['event_id']}.")

        seen_ids.add(event["event_id"])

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
        "transactions": len(by_transaction),
        "purchases": len(purchases),
        "linked_transactions": linked,
        "purchase_outcomes": dict(sorted(outcomes.items())),
    }
