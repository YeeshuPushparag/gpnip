# ADR 0036 — A pool of payment cases without a time

Status: accepted

## Context

A batch is made with dates spread over 90 days. In a card network a payment gets its time when
it arrives. Making payments while they are sent mixes two jobs, and making them takes about as
long for one minute of payments as for many.

## Decision

1. `simulation.pool` makes a **pool**: a fixed number of payments (100,000) in **cases**. A case
   is one honest payment, an honest shopping trip of 2 to 5 payments, or one attack with all its
   payments on one card.
2. A case has **no date**, only the seconds between its records: OTP, approval, capture,
   clearing, settlement, refund and dispute are decided when the pool is built, by the same code
   and fraud patterns as the history. Whoever takes a case gives it a start time.
3. 1% of the payments are fraud, split as in the history. No record says which; the answers go
   to `labels/`. No ready-made fraud signals are made.
4. A large purchase at night may only start between 01:00 and 05:00 UTC.
5. The cases are shuffled, so reading the file from the front picks them at random, each once,
   without loading the pool into memory.
6. Pools are numbered from 1001 (`txn-b1001-...`), stored in `pool/`, which Databricks does not
   read, and never overwritten. The summary is written last and marks a complete pool.

## Consequences

- With 1 million customers, a pool of 100,000 payments is built in under a minute, needs about
  6 GB of memory and is a file of about 28 MB.
- `labels/` also holds the answers of payments that are never sent. Training joins the answers
  to the payments that arrived, so the others are not used.
- Settlements, refunds and disputes are fixed when the pool is built; they are released on their
  day.
