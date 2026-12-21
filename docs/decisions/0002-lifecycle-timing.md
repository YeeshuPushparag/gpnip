# ADR 0002 — Configurable lifecycle timing

Status: accepted

## Context

Every downstream event used to be exactly one millisecond after the previous
one. That hides what the platform is meant to analyse: settlement delays,
late-arriving and out-of-order events, and time-based reconciliation.

## Decision

- `simulation/transactions/timing.py` defines `LifecycleTiming`, with a
  (min, max) delay range for capture, clearing and settlement.
  Defaults: capture 1 minute to 6 hours after authorization, clearing 4 to 36
  hours after capture, settlement 1 to 3 days after clearing.
- Delays are sampled deterministically from `seed`, `transaction_id` and the
  stage, so the same inputs always produce the same timeline.
- The capture, clearing and settlement engines take an optional `delay`
  (a `timedelta`). The default is zero, which preserves the previous
  one-millisecond behaviour, so existing callers and tests are unaffected.
- Event timestamps still strictly increase, as reconciliation requires, and a
  settlement payload's `settlement_timestamp` still equals its event timestamp.

## Consequences

- Callers opt in to realistic timing by passing sampled delays to the engines.
- A later simulation driver will do this for whole batches.
- Pre-authorization events (authentication) have their own short `authentication`
  delay range (5 to 90 seconds), added with the authentication engine (ADR 0008).
