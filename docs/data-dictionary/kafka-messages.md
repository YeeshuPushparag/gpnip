# Kafka messages

Published by `python -m producers.publish` (ADR 0024).

| Part | Content |
|---|---|
| Topic | `payment.` + the event's domain: `authorizations`, `clearing`, `settlements`, `refunds`, `disputes`, `fraud-signals` |
| Key | `transaction_id` (text) |
| Value | The event as JSON, byte for byte the line in `historical/<domain>/batch-NNN.jsonl`. Schema: `schemas/events/payment-event.schema.json` |
| Header `batch` | Batch number as text, for example `3` |
| Header `event_type` | The same as in the value, for routing without parsing |
| Timestamp | When it was **published**, not when the payment happened. Use `event_timestamp` in the value for event time |

What consumers can rely on:

- Events with the same key in one topic are in the order they happened. There is no
  order between topics: a settlement can be read before its authorization.
- An event can appear more than once if its batch was published again. Copies have
  the same `event_id`; deduplicate on it.
- Refunds, reversals and disputes have their own `transaction_id`. `correlation_id`
  links them to the original payment.
- Fraud labels are never in Kafka.
