# Using the simulator and the Kafka programs by hand

The platform runs all of this by itself; these are the commands behind it.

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
server's IAM role, so no keys are needed. Its packages are in
`requirements/generator.txt`. See `docs/decisions/0014-generator-container.md`.
