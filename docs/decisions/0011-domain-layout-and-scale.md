# ADR 0011 — Domain-split output and large runs

Status: accepted

## Context

ADR 0010 wrote one `events.jsonl` per batch and validated every event against
the JSON Schema. The platform specification needs the data split by domain (S3
`historical/<domain>/`, Kafka `payment.<domain>`) and targets 1M customers,
1.2-1.5M cards, 100k-200k merchants and 10-25M historical transactions.

Measured at 100,000 transactions (402,308 events): generation took about 27 s,
full validation about 165 s. Profiling shows about 98% of validation time is
JSON Schema checking (about 0.47 ms per event). A 200,000-customer world took
about 40 s and 340 MB to generate, so a 1M-customer world should take a few
minutes and about 2 GB (extrapolated, not measured).

## Decision

1. **Layout mirrors the specification.** `historical/<domain>/batch-NNN.jsonl`,
   `labels/batch-NNN.jsonl`, `runs/batch-NNN.json`. Domains: transactions,
   authorizations, clearing, settlements, refunds, disputes, fraud-signals.
2. **Event type to domain mapping** lives in `simulation/driver/domains.py`.
   Authentication events go with authorizations (one decision flow), capture
   with clearing, reversals with refunds (both return money). A test requires
   every event type in the schema to have a domain, so a new type cannot be
   added without choosing one.
3. **`transactions` is a record file**, not an event stream: there is no
   transaction event type yet, so it has no Kafka topic.
4. **The run summary is written last** and lists every file with record count
   and SHA-256. A batch counts as existing only when its summary exists, so a
   crashed batch is simply written again.
5. **`--batches N`** runs consecutive batches (batch, seed and 90-day window
   advance by one step each); existing batches are refused before any work.
6. **`--schema-check sample`** checks the first 50 events of every type and
   about 2% of the rest. Duplicate event ids, lifecycle rules, reconciliation
   and linkage still cover every event. Full checking stays the default.

## Consequences

- Output is ready for an S3 upload and a Kafka producer without reshaping.
- Sampling trades certainty for speed: a defect in a rare field beyond the
  first 50 events of a type could pass. Use full checking for contract changes.
- Per-card history restarts every batch, so velocity features are sparse at
  1M-customer scale with small batches.
- Parquet is deferred; JSONL is accepted by Auto Loader.
- A 1M-customer world has not been generated here; the figures above are
  extrapolated from 200k.
