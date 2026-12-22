Written by `python -m simulation.run` (ADR 0010, layout from ADR 0011). All files
are JSON Lines: one JSON object per line, keys sorted, UTF-8.

```text
<out>/
  world/
    manifest.json     settings that built the world, and record counts
    customers.jsonl   cards.jsonl   merchants.jsonl   terminals.jsonl
  historical/
    transactions/batch-001.jsonl   purchase records
    authorizations/batch-001.jsonl AUTHENTICATION_*, AUTHORIZATION_*
    clearing/batch-001.jsonl       CAPTURE_COMPLETED, CLEARING_ACCEPTED
    settlements/batch-001.jsonl    SETTLEMENT_COMPLETED
    refunds/batch-001.jsonl        REFUND_*, REVERSAL_*
    disputes/batch-001.jsonl       DISPUTE_*, CHARGEBACK_*
    fraud-signals/batch-001.jsonl  FRAUD_SIGNAL_RAISED
  labels/batch-001.jsonl           ground-truth fraud labels
  runs/batch-001.json              summary; written last, so its presence means the batch is complete
```

Each event file holds the canonical event envelope and payloads
(`schemas/events/payment-event.schema.json`) in `event_timestamp` order, and
never a fraud label. A domain with no events in a batch gets no file. The event
domains map to the Kafka topics `payment.<domain>` (keyed by `transaction_id`).

## historical/transactions

One purchase per line, with ids such as `txn-b001-000000001`. Fields: customer,
card, merchant, terminal, issuer, acquirer, gateway, amount in minor units,
currency, channel, merchant and card country, `is_cross_border`, status and
timestamp. No label.

## labels/batch-NNN.jsonl

| Field | Meaning |
|---|---|
| `transaction_id` | The purchase |
| `is_fraud` | Ground truth |
| `fraud_scenario` | `CARD_TESTING`, `VELOCITY_BURST`, `FOREIGN_HIGH_VALUE`, `HIGH_VALUE_ANOMALY`, or null |
| `fraud_case_id` | Groups the transactions of one fraud case, e.g. `fraud-case-b001-00001` |

For grading detectors and training only; never an input to scoring.

## runs/batch-NNN.json

`settings` (every setting used, including the fraud, authentication and timing
configuration), `validation` (counts and purchase outcomes), `event_counts`,
`authentication` (challenge, frictionless and decline rates, exemptions, outcomes,
and friction on fraud versus genuine spending), `fraud_detection` (precision,
recall, F1 and case recall against the labels) `files` (every written file with its record count and SHA-256) and `validation.schema_checked` (how many events were checked against the JSON Schema).

Purchase outcomes: `SETTLED`, `DECLINED`, and `AUTHORIZED_NOT_CAPTURED` for
approved payments never captured.
