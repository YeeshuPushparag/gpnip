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
| AWS foundation (Terraform), Jenkins CI, S3 delivery | Done |
| Kafka: MSK cluster (Terraform, manual Jenkins job), producer and check, server commands | Done |
| Airflow on Amazon MWAA (Terraform, manual Jenkins job), first workflow | Done, Databricks step to be added |
| Databricks: Bronze, Silver and Gold, live pipeline, security, monitoring | Done |
| Databricks as a bundle in this repository | Done, deployment through Jenkins to be added |

## Repository layout

```text
simulation/    payment simulator (entities, engines, lifecycle, reconciliation)
producers/     sends a batch from S3 to Kafka, and checks that it arrived
schemas/       canonical event contract (JSON Schema) and examples
databricks/    notebooks, live pipeline and jobs, as a Databricks bundle
docs/          data dictionary and design decisions
tests/         contract and integration tests
```

## Generating a dataset

```bash
# one batch
python -m simulation.run --transactions 5000 --seed 42 --out data

# several consecutive batches (90 days each), faster schema checking
python -m simulation.run --transactions 100000 --batches 5 \
    --schema-check sample --out data
```

The first run creates the world (customers, cards, merchants, terminals) in
`data/world/`; later runs reuse it and add batches of new transactions. Output
mirrors the S3 layout of the platform specification:

```text
data/historical/<domain>/batch-001.jsonl   transactions, authorizations, clearing,
                                           settlements, refunds, disputes, fraud-signals
data/labels/batch-001.jsonl                ground-truth labels, kept apart from events
data/runs/batch-001.json                   summary and file checksums (written last)
```

A run is validated before anything is written, the same settings always give
identical files, and a batch is never overwritten. `--schema-check sample`
checks a sample of events against the JSON Schema (lifecycle, reconciliation and
linkage checks always cover every event), which makes very large runs
practical. Output folders are git-ignored. See
`docs/decisions/0011-domain-layout-and-scale.md` and
`docs/data-dictionary/dataset-files.md`.

## Uploading to S3

```bash
# one-time AWS setup: see terraform/README.md
cd terraform && terraform apply
cd .. && python -m simulation.upload --bucket gpnip-data-<account id> --profile gpnip --out data
```

Only complete batches are uploaded, every file is checked against the checksum
in its run summary first, and an object already in S3 is skipped, so the command
is safe to repeat. Different content under an existing key is an error: batches
are never overwritten. Use `--dry-run` to preview. See `terraform/README.md` and
`docs/decisions/0012-s3-upload-and-aws-foundation.md`.

## Publishing to Kafka

On the generator server, inside the VPC (the brokers are private), these are
`sudo gpnip-publish --batch 3 --rate 200` and `sudo gpnip-check --batch 3`. They run:

```bash
python -m producers.publish --bucket gpnip-data-<account id> --batch 3 --rate 200
python -m producers.check   --bucket gpnip-data-<account id> --batch 3
```

`publish` sends a batch from S3 oldest event first, one topic per domain
(`payment.<domain>`), keyed by `transaction_id`, and succeeds only if Kafka confirmed
every event. `check` reads the topics back and compares them with S3. Fraud labels are
never sent. See `docs/decisions/0024-kafka-producer.md` and
`docs/data-dictionary/kafka-messages.md`.

## Docker

The generator runs in a container on the generator server. The image holds the
simulator, the uploader and the Kafka producer (`requirements/generator.txt`); no
credentials, data or tests.

```powershell
docker build -t gpnip-generator .
docker run --rm -v "${PWD}/data:/data" gpnip-generator simulation.run --transactions 5000 --out /data
```

The entrypoint is `python -m`, so the first argument is the module
(`simulation.run`, `simulation.upload`, `producers.publish`, ...). On an EC2 server the uploader uses the
server's IAM role, so no keys are needed. Requirements are split per image under
`requirements/` (`generator.txt`, `dev.txt`; an Airflow file follows with that
phase). See `docs/decisions/0014-generator-container.md`.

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


## CI pipeline

Jenkins (`https://gpnip-jenkins.pushparag.online`) builds every push to GitHub
using the `Jenkinsfile`:

1. **Test**: the full test suite, in a clean Python container.
2. **Build image**: builds the generator image and runs a small simulation in it.
3. **Push image** (`main` only): pushes to the ECR repository `gpnip-generator`.

The image tag is `src-` plus a hash of the files that go into the image, so a
commit that changes only a README or a test pushes nothing new. The scripts are
in `ci/`; see `ci/README.md` and `docs/decisions/0017-jenkins-pipeline.md` and
`0018-image-tag-from-content.md`.