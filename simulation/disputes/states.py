"""Dispute and chargeback states.

Constants only, so the lifecycle validator, the dispute engine and the refund
engine can share them without importing each other.

A dispute is one transaction that moves through these statuses:

    OPENED -> [UNDER_REVIEW] -> WITHDRAWN
    OPENED -> [UNDER_REVIEW] -> CHARGEBACK_INITIATED
                                   -> CHARGEBACK_COMPLETED  (cardholder wins)
                                   -> CHARGEBACK_REVERSED   (merchant wins)
"""

DISPUTE_REASONS = frozenset({
    "FRAUD",
    "PRODUCT_NOT_RECEIVED",
    "NOT_AS_DESCRIBED",
    "DUPLICATE_PROCESSING",
    "CREDIT_NOT_PROCESSED",
    "INCORRECT_AMOUNT",
})

EVENT_TYPE_BY_STATUS = {
    "OPENED": "DISPUTE_OPENED",
    "UNDER_REVIEW": "DISPUTE_UPDATED",
    "WITHDRAWN": "DISPUTE_UPDATED",
    "CHARGEBACK_INITIATED": "CHARGEBACK_INITIATED",
    "CHARGEBACK_COMPLETED": "CHARGEBACK_COMPLETED",
    "CHARGEBACK_REVERSED": "CHARGEBACK_REVERSED",
}

# Statuses an event type may carry.
STATUSES_BY_EVENT_TYPE = {
    "DISPUTE_OPENED": frozenset({"OPENED"}),
    "DISPUTE_UPDATED": frozenset({"UNDER_REVIEW", "WITHDRAWN"}),
    "CHARGEBACK_INITIATED": frozenset({"CHARGEBACK_INITIATED"}),
    "CHARGEBACK_COMPLETED": frozenset({"CHARGEBACK_COMPLETED"}),
    "CHARGEBACK_REVERSED": frozenset({"CHARGEBACK_REVERSED"}),
}

CHARGEBACK_STATUSES = frozenset({
    "CHARGEBACK_INITIATED",
    "CHARGEBACK_COMPLETED",
    "CHARGEBACK_REVERSED",
})

ALL_STATUSES = frozenset(EVENT_TYPE_BY_STATUS)

TRANSITIONS = {
    "OPENED": frozenset({"UNDER_REVIEW", "WITHDRAWN", "CHARGEBACK_INITIATED"}),
    "UNDER_REVIEW": frozenset({"WITHDRAWN", "CHARGEBACK_INITIATED"}),
    "CHARGEBACK_INITIATED": frozenset(
        {"CHARGEBACK_COMPLETED", "CHARGEBACK_REVERSED"}
    ),
    "WITHDRAWN": frozenset(),
    "CHARGEBACK_COMPLETED": frozenset(),
    "CHARGEBACK_REVERSED": frozenset(),
}

# A dispute that ended in the merchant's favour no longer holds any amount.
INACTIVE_STATUSES = frozenset({"WITHDRAWN", "CHARGEBACK_REVERSED"})

FINAL_STATUSES = frozenset(
    status for status, nxt in TRANSITIONS.items() if not nxt
)


def _all_paths() -> list[list[str]]:
    paths = []

    def walk(path: list[str]) -> None:
        paths.append(path)
        for status in sorted(TRANSITIONS[path[-1]]):
            walk([*path, status])

    walk(["OPENED"])
    return paths


# Every legal sequence of statuses, from the opening onwards.
VALID_STATUS_SEQUENCES = _all_paths()
