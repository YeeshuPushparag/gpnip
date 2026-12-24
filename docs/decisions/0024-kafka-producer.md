# ADR 0024 — The Kafka producer

Status: accepted

## Context

Phase 4 has to bring the generated events into the six topics (ADR 0022). The
events already exist as checked, immutable batches in S3.

## Decision

1. **Publish a finished batch from S3**, not events straight from the simulator. S3
   and Kafka then hold the same events, and any batch can be replayed after the
   cluster was destroyed. Continuous and burst modes come with Airflow.
2. **Oldest first, across all topics**, by merging the batch's files, at a chosen
   rate (`--rate`, 50 a second by default).
3. **Key = `transaction_id`; value = the line from S3, unchanged.** A `batch` header
   says where it came from.
4. **`acks=all` and an idempotent producer.** Retries neither lose, duplicate nor
   reorder events. The command fails unless every single event was confirmed.
5. **The Kafka timestamp is the publishing time.** Retention deletes by that
   timestamp; with the event's own time, older batches would be deleted on arrival.
6. **A separate check command** reads the topics back and compares every event with S3.
   It saves no consumer position, so it can be repeated.
7. **Only event files are read.** The code never asks for `labels/`.
8. **IAM login with the machine's own role; brokers are looked up by cluster name**,
   because every new cluster has new addresses.
9. **`confluent-kafka`**, the client built on librdkafka, and AWS's
   `aws-msk-iam-sasl-signer-python` for the login token.
10. **The generator image is reused.** The producer needs the simulator's domain list
    and S3 rules, and a second image would mean a second repository and build.

## Consequences

- Publishing a batch twice puts its events in Kafka twice. Consumers deduplicate on
  `event_id`, which the Silver layer has to do anyway.
- The tests use the mock cluster built into librdkafka: real client, real protocol, no
  Kafka to install. It has no TLS or IAM, so the first run on the server is the first
  test of the login.
- `check` keeps a 16-byte digest per event, so large batches need memory in proportion.
