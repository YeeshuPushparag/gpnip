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
| Risk-based authentication (OTP / 3-D Secure simulation) | Done (engine and events; authorization integration next) |
| Kafka producers, AWS, Airflow, Databricks | Planned |

## Repository layout

```text
simulation/    payment simulator (entities, engines, lifecycle, reconciliation)
schemas/       canonical event contract (JSON Schema) and examples
docs/          data dictionary and design decisions
tests/         contract and integration tests
```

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
