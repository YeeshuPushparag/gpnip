# GPNIP — Global Payment Network & Intelligence Platform

GPNIP is a synthetic global payment-network simulator and the source system for a
Databricks Lakehouse project. It generates payment lifecycle events (authorization,
capture, clearing, settlement, and later refunds, disputes and fraud signals) that will
be streamed through Amazon MSK and processed into Bronze, Silver and Gold Delta tables.

All data is synthetic. No real card numbers, PINs, CVVs or personal data are generated
or stored.

## Current status

| Area | Status |
|---|---|
| Entity generators (customers, cards, merchants, terminals) | Done |
| Transaction generator | Done |
| Authorization, capture, clearing, settlement engines | Done (multi-capture supported) |
| Lifecycle validation and reconciliation | Done |
| Refunds (own transaction, partial and multiple, failures) | Done |
| Reversals (own transaction, partial and multiple, capture-aware) | Done |
| Disputes and chargebacks (state machine, refund-aware, in-flight cases) | Done |
| Fraud scenarios and ground-truth labels | Done |
| Fraud detection (rule-based scoring, signals, evaluation) | Done |
| Risk-based authentication (OTP / 3-D Secure simulation) | Done (engine, events and authorization integration) |
| Simulation driver (end-to-end run, JSONL dataset, reusable world) | Done |
| Kafka producers, AWS, Airflow, Databricks | Planned |

## Repository layout

```text
simulation/    payment simulator (entities, engines, lifecycle, reconciliation)
schemas/       canonical event contract (JSON Schema) and examples
docs/          data dictionary and design decisions
tests/         contract and integration tests
```

## Generating a dataset

```bash
python -m simulation.run --transactions 5000 --seed 42 --out data
python -m simulation.run --transactions 5000 --seed 43 --batch 2 \
    --as-of 2027-01-15T00:00:00Z --out data
```

The first run creates the world (customers, cards, merchants, terminals) in
`data/world/`; later runs reuse it and add one batch of new transactions each
(`data/batch-001/`, `data/batch-002/`, ...). Each batch holds `events.jsonl`,
`transactions.jsonl`, `labels.jsonl` (kept apart from the events) and
`run_summary.json`. A run is validated before anything is written, and the same
settings always give identical files. Output folders are git-ignored. See
`docs/decisions/0010-simulation-driver.md` and
`docs/data-dictionary/dataset-files.md`.

## Running the tests

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest
```

## Design principles

- Deterministic, seeded generation so tests are reproducible.
- One canonical event envelope (`event_id`, `transaction_id`, `correlation_id`,
  `event_type`, `event_timestamp`, `event_sequence`, `schema_version`, `source_system`).
- Monetary values are decimal strings or integer minor units, never floats.
- Separate engines for each responsibility (authorization, capture, clearing, settlement).

See `docs/data-dictionary/` for entity relationships, the event schema and the
transaction lifecycle.
