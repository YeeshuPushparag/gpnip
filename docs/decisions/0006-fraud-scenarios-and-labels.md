# ADR 0006 — Fraud scenarios and ground-truth labels

Status: accepted

## Context

Generated transactions are independent random purchases, so they contain no
fraud for the platform to find. The fraud intelligence work (anomaly detection,
chargeback risk, cross-border patterns) needs data in which fraud exists, is
recognisable from behaviour, and is known exactly for evaluation.

The project treats fraud as an analytical capability, not a live authorization
decision, and keeps fraud, authentication and authorization as separate engines.

## Decision

- `simulation/fraud/scenarios.py` injects fraud *cases* into generated
  transactions. A case is a few transactions on one victim card that follow a
  pattern:
  - `CARD_TESTING`: a burst of tiny e-commerce purchases at one merchant,
    often followed by one large purchase.
  - `VELOCITY_BURST`: many mid-to-large purchases across merchants in an hour.
  - `FOREIGN_HIGH_VALUE`: one to three high-value purchases abroad.
  - `HIGH_VALUE_ANOMALY`: one very large purchase in the small hours.
- `inject_fraud` merges, re-sorts and renumbers the transactions, so ids stay
  chronological. It must run straight after generation, before authorization.
  Injected transactions are built by the same `build_transaction_record` as
  ordinary ones, so they have exactly the same shape.
- Ground truth is a separate `fraud_labels` dataset: one record per transaction
  (`transaction_id`, `is_fraud`, `fraud_scenario`, `fraud_case_id`). It is
  **not** part of any payment event. Putting the answer in the stream would let a
  detector or model read it, which is label leakage.
- Truth reaches the stream the way it does in a real network: through disputes.
  `generate_disputes(fraud_transaction_ids=...)` disputes fraudulent payments
  far more often, always with reason `FRAUD` and for the full amount.
- Everything is seeded and reproducible. The target `fraud_rate` is met by adding
  whole cases, so the actual share is slightly above it. Scenarios the entities
  cannot support are skipped, and it is an error if none can be built.

## Consequences

- The next step, the detector, can be scored against known labels (precision and
  recall per scenario) without ever seeing them.
- The labels dataset will be written out as its own file or table by the dataset
  writer, separate from event topics.
- Not modelled yet: stolen-card use that follows the customer's normal pattern
  (account takeover without a burst), merchant compromise, and fraud labelled
  late or wrongly.
