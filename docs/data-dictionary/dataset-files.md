# Dataset files

Written by `python -m simulation.run` (ADR 0010). All files are JSON Lines: one
JSON object per line, keys sorted, UTF-8.

```text
<out>/
  world/
    manifest.json     settings that built the world, and record counts
    customers.jsonl   cards.jsonl   merchants.jsonl   terminals.jsonl
  batch-001/
    events.jsonl        every payment event, in event_timestamp order
    transactions.jsonl  the purchase records the events were built from
    labels.jsonl        ground-truth fraud labels
    run_summary.json    settings, counts, rates, SHA-256 of events.jsonl
```

## events.jsonl

The canonical event envelope and payloads (`schemas/events/payment-event.schema.json`),
and nothing else. This is the file a Kafka producer will publish. It never
contains a fraud label.

## transactions.jsonl

One purchase per line, with ids such as `txn-b001-000000001`. Fields: customer,
card, merchant, terminal, issuer, acquirer, gateway, amount in minor units,
currency, channel, merchant and card country, `is_cross_border`, status and
timestamp. No label.

## labels.jsonl

| Field | Meaning |
|---|---|
| `transaction_id` | The purchase |
| `is_fraud` | Ground truth |
| `fraud_scenario` | `CARD_TESTING`, `VELOCITY_BURST`, `FOREIGN_HIGH_VALUE`, `HIGH_VALUE_ANOMALY`, or null |
| `fraud_case_id` | Groups the transactions of one fraud case, e.g. `fraud-case-b001-00001` |

For grading detectors and training only; never an input to scoring.

## run_summary.json

`settings` (every setting used, including the fraud, authentication and timing
configuration), `validation` (counts and purchase outcomes), `event_counts`,
`authentication` (challenge, frictionless and decline rates, exemptions, outcomes,
and friction on fraud versus genuine spending), `fraud_detection` (precision,
recall, F1 and case recall against the labels) and `events_sha256`.

Purchase outcomes: `SETTLED`, `DECLINED`, and `AUTHORIZED_NOT_CAPTURED` for
approved payments never captured.
