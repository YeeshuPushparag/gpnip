# ADR 0035 — Live payments without an end

Status: replaced by ADR 0036 (the pool) and ADR 0037 (the gateway)

## Context

A batch is made in one go and then sent at a set speed, so the live stream had something to
show only for some minutes. A payment network never stops.

## Decision

1. `producers.live` makes a small batch **every minute** (a random number of payments
   between 50 and 100, about 300 events) and sends it spread over that minute, until it is
   stopped. For 100,000 customers that is about one payment a day each, as in real life.
2. Each minute is a complete batch with its files in S3, so checks, backfill and replay work
   as for every other batch.
3. Live batches have the numbers from **1001** on. The nightly workflow uses the numbers
   below, so the two never want the same one.
4. It runs on the generator server as one container (`gpnip-live start`, `status`, `stop`).
   Docker starts it again after a crash or a restart of the server. Airflow does not run it,
   because it has no end; its workflows `gpnip_live_start` and `gpnip_live_stop` only switch
   the payments and the Databricks stream on and off, and end after some minutes.
5. A stop finishes the minute that has begun. After a crash the last batch is sent once more;
   the events keep their ids, so Silver counts them once.
6. The nightly workflow leaves the server on while live payments are sent.

## Consequences

- The purchase times are still spread over the same 90 days as in all batches; "live" is the
  moment an event reaches Kafka. Settlement and chargebacks come days and weeks after a
  purchase, and nobody would wait for them.
- The server, Kafka and the live pipeline run all the time, and cost money all the time.
- It makes about nine small files a minute. For months of live data, bigger batches would be
  better.
