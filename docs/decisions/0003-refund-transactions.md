# ADR 0003 — Refunds are their own transactions

Status: accepted

## Context

A refund returns money from an already captured payment. It could either extend
the original transaction's lifecycle after settlement, or be a separate
transaction that points back to the original. Refunds also arrive later than the
payment, can be partial, can be repeated, and can fail.

## Decision

A refund is its own transaction:

- It has its own `transaction_id` (`refund-<original id>-<nnn>`) and `refund_id`
  (`rfd-<original id>-<nnn>`).
- It shares the original payment's `correlation_id`, so everything that belongs
  together can still be traced.
- Its payload carries `original_transaction_id` as the link to the original.
- Its lifecycle is `REFUND_REQUESTED` (sequence 1) followed by at most one
  `REFUND_COMPLETED` or `REFUND_FAILED` (sequence 2).
- Refund events use `schema_version` 1.1. Existing 1.0 events are unchanged.

Eligibility and reconciliation live in `simulation/refunds/engine.py`:

- The original must be an approved authorization with at least one completed
  capture.
- Requested and completed refunds in aggregate cannot exceed the captured
  amount. Failed refunds do not use up refundable amount.
- A refund cannot precede the original capture.

## Why

- Each transaction's lifecycle stays self-contained, so the payment lifecycle
  validator and reconciliation keep working unchanged.
- Multiple and partial refunds are natural: each one is its own small lifecycle.
- Kafka keyed by `transaction_id` places a refund on its own partition. Refunds
  can therefore arrive before or after related payment events, which Silver
  processing already has to handle (out-of-order and late events).

## Consequences

- Checks that span a payment and its refunds happen in `reconcile_refunds`, not
  in the single-transaction lifecycle validator. Silver processing will do the
  equivalent join on `original_transaction_id`.
- Clearing and settlement of the refund credit itself are not modelled yet.
- Reversals (releasing an authorization) are a separate concept and are handled
  in their own step.
