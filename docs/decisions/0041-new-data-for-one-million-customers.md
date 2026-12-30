# ADR 0041 — One million customers, and a history that ends now

Status: accepted

## Context

About one payment for each customer a day gives a load where Spark makes sense only with many
customers. The old history was made for 100,000 of them, with complete payment lives far into
the future, and live payments (ADR 0037) have to continue it.

## Decision

1. The world has **1 million customers, 1.5 million cards and 100,000 merchants**. The history has
   2 million payments in 20 batches: enough for the fraud model, which looks back 2 hours at most.
2. `simulation.run --until now` makes the batches **one history that ends at this moment**. All
   cover the same 90 days. What happens later goes to `waiting/<date>/`, so the daily files are
   full from the first night, and nothing in the lakehouse lies in the future.
3. The generator server is a **`t3.large`** with 8 GB.
4. The notebook `10_start_again` empties the tables and forgets the checkpoints. It changes nothing
   without a sentence typed by hand. Nothing starts it by itself. The order of all steps is in
   `docs/operations/start-again.md`.

## Consequences

- The old files must leave S3 first, since an upload never overwrites. The bucket keeps deleted
  versions for some time.
- One payment a customer a day for 90 days would be 90 million. That is too much for Databricks
  Free Edition, so a customer has two payments in the history on average.
- The comparison of the model with the old rules uses the history only: the rules never saw the
  live payments.
