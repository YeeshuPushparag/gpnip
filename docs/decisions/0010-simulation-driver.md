# ADR 0010 — Simulation driver and dataset files

Status: accepted; the output layout is superseded by ADR 0011

## Context

The engines were only ever run from tests. The platform needs one command that
runs the whole payment network and writes a dataset for the Kafka and Databricks
stages, without any cloud dependency.

## Decision

- **One command.** `python -m simulation.run` runs, in order: transactions,
  fraud injection, fraud scoring, authentication, authorization, capture,
  clearing and settlement, refunds, reversals, disputes and chargebacks, and
  fraud signals (`simulation/driver/pipeline.py`).
- **World created once, then reused.** Customers, cards, merchants and terminals
  are saved in `<out>/world/` with a manifest of the settings that built them.
  Later runs load them and only generate transactions. Asking for a different
  world without `--regenerate-world` is an error, so a run never silently uses
  the wrong one. Without a size, the
  saved world is used as it is. Two seeds: `--world-seed` (the world) and `--seed` (a
  batch); without `--seed` it is 41 plus the batch number, so batches never repeat.
- **Batches.** `--batch N` is part of every transaction id
  (`txn-b002-000000001`) and fraud case id, so batches can share one dataset
  without id collisions. A batch folder is never overwritten.
- **Validated before writing.** Every event must match its schema definition,
  event ids must be unique, each transaction's events must form a valid
  lifecycle, captured and declined purchases must reconcile, and every refund,
  reversal, dispute and fraud signal must point at a purchase in the run and share
  its correlation id. A failing run writes nothing.
- **Deterministic files.** Sorted keys, compact JSON, `\n` line endings, events in
  time order. The same world and settings give identical bytes; the summary holds
  the SHA-256 of `events.jsonl`.
- **Labels stay apart.** Ground truth goes to `labels.jsonl` only. Events and
  `transactions.jsonl` carry no label.
- **Capture plan.** Of approved payments, 4% are never captured (and may be
  cancelled by a reversal) and 5% are captured in part; the rest are captured in
  full. Both rates are settings.
- **Lifecycles are complete.** Events are not cut off at `--as-of`: settlement,
  refunds and chargebacks can be timestamped after it. `--as-of` sets the end of
  the 90-day purchase window only.

## Fix made on the way

`generate_merchants` measured `created_at` against the real clock, so the same
seed gave different merchants on different days. It now takes an optional
`as_of` (default unchanged); the driver passes the world's, so the world is
reproducible from its settings.

## Consequences

- A batch cannot see earlier batches: the fraud detector's per-card history
  starts empty each run, so a card used across batches loses its velocity and
  travel context at the boundary.
- Refunds, reversals, disputes and signals use each generator's default
  probabilities; they are not yet run settings.
- Event timestamps beyond `--as-of` mean a replay has to order by
  `event_timestamp`, not by file position, if it wants a live-looking stream.
- The whole batch is held in memory; fine for hundreds of thousands of events,
  not for millions.
