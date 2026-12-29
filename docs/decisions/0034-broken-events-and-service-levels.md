# ADR 0034 — Broken events are repaired and replayed; service levels are measured

Status: accepted

## Context

Broken events were kept in `silver.events_quarantine`, but there was no way back from there.
The live pipeline only counted what it dropped. And nobody had written down how late or how
incomplete the data may be.

## Decision

1. **Dead-letter tables.** `silver.events_quarantine` for the daily job and the new
   `realtime.events_broken` for the live pipeline keep the original text and the reason.
   There is no dead-letter topic in Kafka: the consumer finds the problem, and Bronze has
   every message anyway.
2. **Repair** (`src/lakehouse/replay.py`) uses only what the event itself says: the key gives
   a missing transaction id, the text gives the right key, and a date in another format is
   rewritten. Nothing is guessed.
3. **Replay** (job `gpnip_replay`) appends the repaired event to Bronze, marked `replay`, and
   runs the daily job. So a repaired event takes the same way as every other event, and
   `MERGE` keeps it from counting twice.
4. An event that cannot be repaired, for example a cut-off one, has to be **published again**
   from S3. The next replay sees that the good one arrived and settles the broken one.
5. The quarantine is never changed. `silver.events_replayed` says what was settled and how,
   and the view `monitoring.broken_events` shows what still waits.
6. **Service levels** are written in `src/lakehouse/sla.py`, measured by the checks at the
   end of every daily run, and kept in `monitoring.sla_results`:

   | Promise | At most |
   |---|---|
   | results are ready after the start of the daily job | 15 minutes |
   | a new event is in Silver after it was published | 24 hours |
   | a live event reaches Databricks | 10 seconds |
   | broken events that wait for a repair | 0.1 percent |

   A missed one is a WARN: the data is still right, so the job goes on and the daily alert
   reports it. A run that takes too long also sends an email while it is still running.
7. `gpnip-publish --damage N` breaks N settlement events on purpose, so all of this can be
   tested with real messages.

## Consequences

- Two events with the same text but another key are now different messages for the check
  "no event was lost", because a wrong key is one of the mistakes.
- Personal data is not in the events, so the quarantine needs no masks.
- If the daily job never runs, its service levels are not measured either. Somebody outside
  has to notice that; in this project it is Airflow, which starts the job and waits.
