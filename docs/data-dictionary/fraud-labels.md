# GPNIP — Fraud Labels

Ground truth for simulated fraud. This is a dataset of its own, not an event:
it is never published on the payment topics, so detectors and models cannot read
the answer from the stream.

Produced by `inject_fraud` (`simulation/fraud/scenarios.py`), one record per
transaction.

| Field | Data Type | Description |
|---|---|---|
| transaction_id | STRING | The labelled transaction |
| is_fraud | BOOLEAN | True for injected fraud |
| fraud_scenario | STRING or null | `CARD_TESTING`, `VELOCITY_BURST`, `FOREIGN_HIGH_VALUE` or `HIGH_VALUE_ANOMALY`; null when not fraud |
| fraud_case_id | STRING or null | `fraud-case-NNNNN`, shared by all transactions of one case; null when not fraud |

## Scenarios

| Scenario | Pattern |
|---|---|
| CARD_TESTING | 4 to 10 purchases of 1.00 to 5.00 at one e-commerce merchant within minutes, often then one large purchase |
| VELOCITY_BURST | 5 to 12 mid-to-large purchases across merchants within an hour |
| FOREIGN_HIGH_VALUE | 1 to 3 high-value purchases abroad (electronics, airlines, department stores) within a few hours |
| HIGH_VALUE_ANOMALY | one very large purchase between 01:00 and 04:59 UTC |

## How truth reaches the stream

Fraudulent payments are disputed more often, with dispute reason `FRAUD`
(`generate_disputes(fraud_transaction_ids=...)`). Chargeback risk models can
therefore be trained from the event stream, and checked against this dataset.

## Rules

1. Every transaction has exactly one label.
2. All transactions of a fraud case share one card.
3. Labels never appear in a payment, refund, reversal or dispute event.

## Grading a detector

`evaluate_detector(assessments, labels)` (`simulation/fraud/evaluation.py`)
compares a detector's risk levels with these labels and reports precision,
recall, F1 and false-positive rate, plus recall per scenario and per fraud case.
Labels are used only to grade, never to score.
