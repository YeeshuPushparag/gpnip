# Databricks notebook source
# MAGIC %md
# MAGIC # Repair and replay
# MAGIC Repairs the broken events that wait in quarantine and puts them into Bronze again. The daily job then
# MAGIC treats them like new events. What cannot be repaired needs a good copy in a new file.

# COMMAND ----------

import os
import sys

from pyspark.sql import functions as F

# The shared functions are in databricks/src.
sys.path.append(os.path.abspath("../src"))
from lakehouse.events import parse_events
from lakehouse.replay import event_id_in, repair
from lakehouse.topics import DOMAINS, bronze_table

# COMMAND ----------

# More than this is not a few bad events but a broken producer: repair that first.
MOST = 10_000

waiting = spark.table("gpnip.monitoring.broken_events").where("status = 'waiting'").limit(MOST + 1).collect()

if len(waiting) > MOST:
    raise Exception(f"More than {MOST} broken events are waiting. Look at the producer first")

print(f"{len(waiting)} broken events are waiting")

# COMMAND ----------

TABLES = {f"payment.{domain}": bronze_table(domain) for domain in DOMAINS}
repaired = []

for row in waiting:
    fixed = repair(row.key, row.value)

    if fixed and row.topic in TABLES:
        repaired.append((row.value_hash, row.topic, row.batch, *fixed))

candidates = spark.createDataFrame(
    repaired, "value_hash string, topic string, batch string, key string, value string")

# Repaired is not enough: it has to pass the same check as every other event.
good = parse_events(candidates).where("problem IS NULL").select("value_hash", "topic", "batch", "key", "value")

# COMMAND ----------

for topic, table in TABLES.items():
    events = good.where(F.col("topic") == topic)

    if events.isEmpty():
        continue

    (
        events.select(
            "key", "value", "batch",
            F.lit("replay").alias("topic"),
            F.lit(None).cast("int").alias("partition"),
            F.lit(None).cast("bigint").alias("offset"),
            F.current_timestamp().alias("published_at"),
            F.current_timestamp().alias("_ingested_at"),
        )
        .write.mode("append").saveAsTable(table)
    )

# Written after Bronze. If the notebook stops in between, the next run sends the events again,
# and Silver ignores the copies.
(
    good.select("value_hash", F.lit("repaired").alias("how"), F.current_timestamp().alias("replayed_at"))
    .write.mode("append").saveAsTable("gpnip.silver.events_replayed")
)

# COMMAND ----------

# An event that could not be repaired is settled too, once the good one arrived from its source.
done = {row.value_hash for row in spark.table("gpnip.silver.events_replayed").collect()}
rest = [(row.value_hash, event_id_in(row.value)) for row in waiting if row.value_hash not in done]

(
    spark.createDataFrame(rest, "value_hash string, event_id string")
    .join(spark.table("gpnip.silver.events").select("event_id"), "event_id", "left_semi")
    .select("value_hash", F.lit("published again").alias("how"), F.current_timestamp().alias("replayed_at"))
    .write.mode("append").saveAsTable("gpnip.silver.events_replayed")
)

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT status, problem, count(*) AS events, collect_set(batch) AS batches,
# MAGIC        CASE WHEN status = 'waiting' THEN 'deliver a good copy in a new file' ELSE '' END AS what_to_do
# MAGIC FROM gpnip.monitoring.broken_events
# MAGIC GROUP BY status, problem
# MAGIC ORDER BY status DESC, problem;
