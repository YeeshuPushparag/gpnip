# ADR 0039 — The nightly job reads files and calculates only what is new

Status: accepted

## Context

The daily job read the events from Kafka, was started by Airflow, and calculated three tables with
one row per payment completely every time. With new payments every day that work only grows, and
a night without Kafka brought nothing.

## Decision

1. The job reads **everything from S3** with Auto Loader. Kafka is only for the live pipeline.
2. It starts **by itself at 02:00** Indian time, one hour after the daily files (ADR 0038).
3. Only what is new is calculated:
   - fraud clues: cards with a new payment, from 2 hours before it, and their last payment before;
   - payments: those with a new event or a new purchase, always from all their events;
   - facts: the Change Data Feed of the payments.
4. A payment that arrives late corrects the clues of the card's later payments. Its own score is
   made when it arrives; a score that was given is not changed.
5. Two checks watch the new way: every settlement reached its payment, and the fact table knows
   the newest status.

## Consequences

- The result is the same as a complete calculation. This was compared with 2.1 million payments:
  one batch was taken out, added again the new way, and there was no difference.
- The checkpoints belong to the tables. A table that is made again needs new checkpoints.
- A changed currency rate needs a complete calculation of the fact table.
- An event is in the tables on the next morning, not at once. For "at once" there is the live view.
