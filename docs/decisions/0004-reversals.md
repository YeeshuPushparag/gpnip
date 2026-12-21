# ADR 0004 — Reversals as linked transactions

Status: accepted

## Context

A refund returns money that was already captured. A reversal is different: it
releases an authorization hold that was never captured, in full or in part.
Both need to be visible to the downstream platform, and both must not corrupt
the payment lifecycle they relate to.

## Decision

- A reversal is its own transaction, like a refund. It has its own
  `transaction_id` (`reversal-<original>-NNN`), shares the original payment's
  `correlation_id`, and references the original through
  `original_transaction_id` and `authorization_id`.
- Event types `REVERSAL_REQUESTED` and `REVERSAL_COMPLETED` use
  `schema_version` 1.1. Version 1.0 stays valid and unchanged.
- A reversal is `REQUESTED` (sequence 1), then optionally `COMPLETED`
  (sequence 2). Reasons: `CUSTOMER_CANCELLED`, `MERCHANT_CANCELLED`,
  `ORDER_PARTIALLY_FULFILLED`, `PROCESSING_ERROR`, `TIMEOUT`.
- The rule that ties it together is `captured + reversed <= authorized`.
  Requested and completed reversals both hold their amount, so a pending
  reversal already blocks that amount from being reversed again or captured.
- The capture engine takes optional `reversal_events`, so a reversed
  authorization cannot be captured past what is left. Callers that do not pass
  them behave exactly as before.
- Reversal and refund events are rejected inside a payment lifecycle, so a
  payment can never be silently mixed with its linked transactions.
- Payment summarising (authorization, captured total, timestamps) is shared
  between refunds and reversals in `simulation/transactions/payment_summary.py`;
  parsing helpers live in `simulation/transactions/common.py`.

## Consequences

- An authorization-only payment is now a legitimate, reconcilable outcome
  through `reconcile_reversals`; `reconcile_payment_lifecycle` still requires
  a capture.
- Disputes and chargebacks can reuse `summarize_payment`.
- Not modelled yet: a reversal failure event.
