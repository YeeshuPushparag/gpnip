# ADR 0038 — Daily files, and what Airflow does

Status: accepted

## Context

The gateway keeps everything that happens to a payment later (capture, clearing, settlement,
refund, dispute) in `waiting/<date>/`. A real bank delivers such events as a file once a day.
Airflow made one batch a night, sent it through Kafka and started Databricks.

## Decision

1. `producers.daily` delivers the days that are over: one file for each kind,
   `historical/<domain>/daily-<date>.jsonl`. It takes **every** waiting file up to the date that no
   earlier delivery took, so missed nights and late payments need no special care.
2. A **plan** is written first and a **summary** last (`deliveries/`). After a crash the same plan
   gives the same files. Nothing in S3 is deleted or overwritten.
3. Airflow does work that starts and ends, on the producing side only:

   | Workflow | When | What |
   |---|---|---|
   | `gpnip_fill_pool` | every hour | the next pool, if fewer than two are waiting |
   | `gpnip_daily_files` | 01:00 Indian time | the daily files, and a check of them |
   | `gpnip_live_start`, `gpnip_live_stop` | by hand | server, gateway and stream on and off |

4. Databricks runs its nightly job by itself, on its own schedule, and reads S3. Airflow does
   not start it any more.
5. The last workflow that uses the server switches it off, unless the gateway is on.

## Consequences

- With a real bank that delivers the files, Databricks alone would be enough.
- If the daily files are late, the nightly job runs without them and takes them the next night.
- Without Airflow the payments end when the pools are used up, and the settlements wait.
- A payment sent after its settlement day was delivered brings that settlement with the next
  delivery.
