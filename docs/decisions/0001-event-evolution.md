# ADR 0001 — Event evolution and pre-authorization events

Status: accepted

## Context

The first five event types (`AUTHORIZATION_APPROVED`, `AUTHORIZATION_DECLINED`,
`CAPTURE_COMPLETED`, `CLEARING_ACCEPTED`, `SETTLEMENT_COMPLETED`) assumed the
authorization decision is always `event_sequence` 1 and that no other event type
exists. Refunds, disputes, fraud signals and risk-based authentication (OTP /
3-D Secure) all require events outside that shape, and authentication
challenges happen *before* the issuer's authorization decision.

## Decision

1. **Event-type registry.** `simulation/transactions/event_types.py` is the single
   place that lists lifecycle event types and where they may appear:
   pre-authorization, authorization, post-authorization.
2. **Pre-authorization events.** Authentication events (`AUTHENTICATION_CHALLENGE_REQUESTED`,
   `AUTHENTICATION_SUCCEEDED`, `AUTHENTICATION_FAILED`, `AUTHENTICATION_EXPIRED`)
   share the transaction's `transaction_id` and `correlation_id` and take the first
   sequence numbers. The authorization decision follows them in sequence.
3. **Backward compatible.** A transaction without pre-authorization events is
   unchanged: authorization is sequence 1, and every existing event, test and
   example stays valid.
4. **Authentication and authorization stay separate decisions.** Lifecycle and
   reconciliation only validate structure and ordering. They do not make an
   authentication success imply an approval.
5. **Schema versioning.** The JSON schema is strict
   (`unevaluatedProperties: false`, `additionalProperties: false`), so any new field
   or event payload requires a schema version bump. New event types and payloads
   will be added under `schema_version` 1.1 while 1.0 events remain valid.

## Consequences

- Event types listed in the registry but not yet in `payment-event.schema.json`
  (the authentication events) have no payload contract yet. The contract is added
  with the authentication engine (see ADR 0008).
- Refunds and disputes still need an explicit decision on whether they use their
  own `transaction_id` (sharing the original's `correlation_id`) or extend the
  original lifecycle. That decision is recorded in a later ADR.
