"""Central registry of lifecycle event types.

Keeping the registry in one place lets the lifecycle validator, the
reconciliation logic and the engines agree on which events exist and where
they may appear in a transaction's lifecycle.

Lifecycle shape:

    [pre-authorization events] -> authorization decision -> [post-authorization events]

Pre-authorization events (for example cardholder authentication challenges)
happen before the issuer decides. They share the transaction's
``transaction_id`` and ``correlation_id`` and take the first event sequence
numbers, so the authorization decision follows them in sequence.

Transactions that have no pre-authorization events are unchanged: the
authorization decision is event_sequence 1.

Refunds are separate transactions. A refund has its own ``transaction_id``,
shares the original payment's ``correlation_id`` and references the original
through ``original_transaction_id`` in its payload:

    REFUND_REQUESTED -> REFUND_COMPLETED | REFUND_FAILED

Reversals are separate transactions too. A reversal releases the uncaptured part
of an authorization (a refund, by contrast, returns money that was captured):

    REVERSAL_REQUESTED -> REVERSAL_COMPLETED

Disputes are separate transactions as well. A dispute opens against a captured
payment and may end in a chargeback (see simulation/disputes/states.py):

    DISPUTE_OPENED -> [DISPUTE_UPDATED] -> CHARGEBACK_INITIATED
        -> CHARGEBACK_COMPLETED | CHARGEBACK_REVERSED

Authentication is a pre-authorization challenge: a request, then exactly one
outcome (see ``VALID_AUTHENTICATION_SEQUENCES``). Payments that need no challenge
carry no authentication events at all.

A fraud signal is a single event, raised by the fraud engine after the
authorization decision, for a payment that scored MEDIUM or HIGH risk:

    FRAUD_SIGNAL_RAISED
"""

AUTHORIZATION_TYPES = frozenset({
    "AUTHORIZATION_APPROVED",
    "AUTHORIZATION_DECLINED",
})

PRE_AUTHORIZATION_TYPES = frozenset({
    "AUTHENTICATION_CHALLENGE_REQUESTED",
    "AUTHENTICATION_SUCCEEDED",
    "AUTHENTICATION_FAILED",
    "AUTHENTICATION_EXPIRED",
})

VALID_AUTHENTICATION_SEQUENCES = [
    ["AUTHENTICATION_CHALLENGE_REQUESTED", "AUTHENTICATION_SUCCEEDED"],
    ["AUTHENTICATION_CHALLENGE_REQUESTED", "AUTHENTICATION_FAILED"],
    ["AUTHENTICATION_CHALLENGE_REQUESTED", "AUTHENTICATION_EXPIRED"],
]

POST_AUTHORIZATION_TYPES = frozenset({
    "CAPTURE_COMPLETED",
    "CLEARING_ACCEPTED",
    "SETTLEMENT_COMPLETED",
})

REFUND_TYPES = frozenset({
    "REFUND_REQUESTED",
    "REFUND_COMPLETED",
    "REFUND_FAILED",
})

REVERSAL_TYPES = frozenset({
    "REVERSAL_REQUESTED",
    "REVERSAL_COMPLETED",
})

DISPUTE_TYPES = frozenset({
    "DISPUTE_OPENED",
    "DISPUTE_UPDATED",
    "CHARGEBACK_INITIATED",
    "CHARGEBACK_COMPLETED",
    "CHARGEBACK_REVERSED",
})

FRAUD_SIGNAL_TYPES = frozenset({
    "FRAUD_SIGNAL_RAISED",
})

# Events that make up one payment (purchase) lifecycle.
PAYMENT_LIFECYCLE_TYPES = (
    PRE_AUTHORIZATION_TYPES
    | AUTHORIZATION_TYPES
    | POST_AUTHORIZATION_TYPES
)

LINKED_TRANSACTION_TYPES = (
    REFUND_TYPES | REVERSAL_TYPES | DISPUTE_TYPES | FRAUD_SIGNAL_TYPES
)

ALLOWED_EVENT_TYPES = PAYMENT_LIFECYCLE_TYPES | LINKED_TRANSACTION_TYPES
