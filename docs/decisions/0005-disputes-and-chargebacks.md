# ADR 0005 — Disputes and chargebacks as one linked transaction

Status: accepted

## Context

A cardholder can challenge a captured payment. The issuer may then charge the
amount back to the merchant, and the merchant may contest it. The platform needs
this history, and it must not recover the same money twice (a refund plus a
chargeback).

## Decision

- A dispute is its own transaction, like a refund or reversal: own
  `transaction_id` (`dispute-<original>-NNN`), the original payment's
  `correlation_id`, and `original_transaction_id` in the payload. One
  transaction carries the whole case, including its chargeback.
- The five event types from the lifecycle document are used, all at
  `schema_version` 1.1: `DISPUTE_OPENED`, `DISPUTE_UPDATED`,
  `CHARGEBACK_INITIATED`, `CHARGEBACK_COMPLETED`, `CHARGEBACK_REVERSED`.
- The payload carries a `dispute_status`. `DISPUTE_UPDATED` covers both
  `UNDER_REVIEW` and `WITHDRAWN`. The other event types map to one status each.
  Chargeback events also carry a `chargeback_id` (and dispute events must not).
- Legal paths are defined once, in `simulation/disputes/states.py`, and shared
  by the lifecycle validator and the engine:

      OPENED -> [UNDER_REVIEW] -> WITHDRAWN
      OPENED -> [UNDER_REVIEW] -> CHARGEBACK_INITIATED
                                    -> CHARGEBACK_COMPLETED  (cardholder wins)
                                    -> CHARGEBACK_REVERSED   (merchant wins)

- The engine is a small state machine: `open_dispute` creates the opening
  event and `advance_dispute` adds the next legal event. This keeps a dispute
  that is still in progress representable, which matters for a dataset cut at a
  point in time.
- Reasons use network-neutral codes (`FRAUD`, `PRODUCT_NOT_RECEIVED`,
  `NOT_AS_DESCRIBED`, `DUPLICATE_PROCESSING`, `CREDIT_NOT_PROCESSED`,
  `INCORRECT_AMOUNT`). `FRAUD` disputes are the natural link to fraud labels
  once the fraud engine exists.
- A dispute must open after the first capture and within 120 days of the last
  one.
- Money rule: active disputes plus requested or completed refunds cannot exceed
  the captured amount. A dispute holds its amount until it ends in the
  merchant's favour (withdrawn, or chargeback reversed). Both engines enforce it
  at creation: `open_dispute(..., refund_events=...)` and
  `create_refund(..., dispute_events=...)`. Callers that pass nothing behave
  exactly as before.
- Timing adds four stages (`dispute`, `dispute_review`, `chargeback`,
  `chargeback_resolution`) with defaults of days to weeks, and the generator
  accepts `as_of` so disputes can be left in flight.

## Consequences

- A payment can now have refunds, reversals and disputes side by side, each as
  its own transaction tied together by `correlation_id`.
- The refund engine imports only `simulation/disputes/amounts.py`, never the
  dispute engine, which avoids a circular import.
- Not modelled yet: the settlement debit or credit that follows a completed or
  reversed chargeback, representment evidence, pre-arbitration, and several
  chargebacks per dispute.
