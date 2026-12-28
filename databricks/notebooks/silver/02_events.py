# Databricks notebook source
# MAGIC %md
# MAGIC # Silver: events
# MAGIC Opens and checks every event. Good ones go to `events` once, broken ones to `events_quarantine`.

# COMMAND ----------

import os
import sys
from functools import reduce

# The shared functions are in databricks/src.
sys.path.append(os.path.abspath("../../src"))
from lakehouse.events import parse_events
from lakehouse.topics import DOMAINS, bronze_table

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE VOLUME IF NOT EXISTS gpnip.silver.checkpoints
# MAGIC COMMENT 'Stream progress for the Silver tables. Do not edit or delete by hand';
# MAGIC
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.silver.events (
# MAGIC   event_id        STRING NOT NULL,
# MAGIC   transaction_id  STRING NOT NULL,
# MAGIC   correlation_id  STRING,
# MAGIC   event_type      STRING NOT NULL,
# MAGIC   event_timestamp TIMESTAMP NOT NULL,
# MAGIC   event_sequence  INT NOT NULL,
# MAGIC   schema_version  STRING,
# MAGIC   source_system   STRING,
# MAGIC   payload         VARIANT,
# MAGIC   batch           STRING,
# MAGIC   published_at    TIMESTAMP,
# MAGIC   _ingested_at    TIMESTAMP,
# MAGIC   CONSTRAINT events_pk PRIMARY KEY (event_id)
# MAGIC )
# MAGIC COMMENT 'Every good event once';
# MAGIC
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.silver.events_quarantine (
# MAGIC   problem      STRING NOT NULL,
# MAGIC   key          STRING,
# MAGIC   value        STRING,
# MAGIC   batch        STRING,
# MAGIC   topic        STRING,
# MAGIC   partition    INT,
# MAGIC   offset       BIGINT,
# MAGIC   published_at TIMESTAMP,
# MAGIC   _ingested_at TIMESTAMP
# MAGIC )
# MAGIC COMMENT 'Broken events with the original text and the reason';

# COMMAND ----------

# This function stays in the notebook: a stream sends it to other machines, which cannot import src/.
def save_events(batch, batch_id):
    batch.createOrReplaceTempView("new_events")

    batch.sparkSession.sql("""
        MERGE INTO gpnip.silver.events AS t
        USING (
          SELECT * EXCEPT (key, value, topic, partition, offset, problem)
          FROM new_events
          WHERE problem IS NULL
          QUALIFY row_number() OVER (PARTITION BY event_id ORDER BY published_at) = 1
        ) AS s
        ON t.event_id = s.event_id
        WHEN NOT MATCHED THEN INSERT *
    """)

    batch.sparkSession.sql("""
        MERGE INTO gpnip.silver.events_quarantine AS t
        USING (
          SELECT problem, key, value, batch, topic, partition, offset, published_at, _ingested_at
          FROM new_events
          WHERE problem IS NOT NULL
        ) AS s
        ON  t.topic = s.topic AND t.partition = s.partition
        AND t.offset = s.offset AND t.published_at = s.published_at
        WHEN NOT MATCHED THEN INSERT *
    """)

# COMMAND ----------

streams = [spark.readStream.table(bronze_table(domain)) for domain in DOMAINS]
all_events = reduce(lambda a, b: a.unionByName(b), streams)

(
    parse_events(all_events)
    .writeStream
    .foreachBatch(save_events)
    .option("checkpointLocation", "/Volumes/gpnip/silver/checkpoints/events_all")
    .trigger(availableNow=True)
    .start()
    .awaitTermination()
)

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT count(*)                                              AS events,
# MAGIC        count(DISTINCT event_id)                              AS different_events,
# MAGIC        (SELECT count(*) FROM gpnip.silver.events_quarantine) AS in_quarantine
# MAGIC FROM gpnip.silver.events;
