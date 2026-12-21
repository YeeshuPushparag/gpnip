# ADR 0007 — Rule-based fraud detector and fraud signals

Status: accepted

## Context

Step 5 put fraud, and its ground truth, into the data. The platform now needs a
detector that finds it from behaviour, a way to publish what it finds, and a way
to measure how well it does. The project treats fraud as an analytical
capability, not a live authorization decision, and keeps the fraud,
authentication and authorization engines separate. The later authentication
engine needs a fraud risk score as one of its inputs.

## Decision

- **Rule-based, config-driven.** `simulation/fraud/detector.py` scores each
  transaction by summing the points of the rules it triggers (capped at 100):
  `HIGH_VELOCITY`, `MERCHANT_BURST`, `CARD_TESTING`, `IMPOSSIBLE_TRAVEL`,
  `CROSS_BORDER_HIGH_VALUE`, `HIGH_VALUE`, `NIGHT_HIGH_VALUE`. Every threshold,
  window and point value lives in the frozen, validated `FraudConfig`. Scores map
  to `LOW` (below 40), `MEDIUM` (40 to 69) and `HIGH` (70 and above).
- **No leakage, in both directions.**
  - The detector never receives labels: `score_transactions(transactions,
    config)` has no parameter for them, and labels in the input are ignored.
  - Features for a transaction use only the same card's *earlier* transactions
    (`features.py`), so appending newer transactions never changes an older score
    and input order does not matter.
- **Signals are events.** A MEDIUM or HIGH assessment raises one
  `FRAUD_SIGNAL_RAISED` event (`schema_version` 1.1), as its own transaction
  (`fraud-signal-<original>`) with the payment's `correlation_id` and
  `original_transaction_id`, timestamped after the authorization decision by a
  sampled `fraud_analysis` delay (1 second to 5 minutes). The payload holds the
  score, level, rules and model version, and never a label. LOW assessments raise
  no event, to keep the stream proportionate; scores for every transaction remain
  available from `score_transactions`.
- **Graded after the fact.** `simulation/fraud/evaluation.py` compares
  assessments with the labels: precision, recall, F1 and false-positive rate,
  recall per scenario, and per fraud case (a case is detected when any of its
  transactions is flagged).
- Signals are not an authorization input in this step. The authentication engine
  reads the assessment's score (ADR 0008).

## Measured behaviour

On 3,000 generated transactions plus 3% injected fraud (seed 3):

| Threshold | Flagged | Precision | Recall | Case recall |
|---|---|---|---|---|
| MEDIUM and above | 142 | 0.55 | 0.77 | 26 of 26 cases |
| HIGH only | 52 | 1.00 | 0.52 | |

Most false alarms are legitimate high-value purchases at night, and foreign
purchases in electronics and airline categories.

## Consequences

- These figures are for a rule baseline on *synthetic* fraud written to the same
  patterns the rules look for, so they show that the pipeline works and that
  thresholds trade precision against recall. They are not a claim about
  real-world accuracy. The machine-learning work in Databricks is where
  detection quality is meant to improve.
- Card testing is only caught from its fourth purchase, because the first few
  tiny purchases look innocent until a pattern exists. Case-level recall is high
  while transaction-level recall is lower; this is inherent to history-based
  scoring.
- Not modelled yet: per-customer baselines (a "normal" spend for each card),
  merchant-level risk, and a score that adapts over time.
