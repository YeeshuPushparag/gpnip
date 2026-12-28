# Databricks notebook source
# MAGIC %md
# MAGIC # Bronze: events from Kafka
# MAGIC Loads the new events of the six topics, one table and one checkpoint per topic.

# COMMAND ----------

import os
import sys

from pyspark.sql import functions as F

# The shared functions are in databricks/src.
sys.path.append(os.path.abspath("../../src"))
from lakehouse.topics import DOMAINS, bronze_table, cluster_id

# COMMAND ----------

dbutils.widgets.text("kafka_brokers", "")
BROKERS = dbutils.widgets.get("kafka_brokers").strip()

# A new cluster counts its offsets from 0 again, so it gets its own checkpoints.
CHECKPOINTS = f"/Volumes/gpnip/bronze/checkpoints/kafka_{cluster_id(BROKERS)}"
print(CHECKPOINTS)

# COMMAND ----------

def start_topic(domain):
    """Start loading the new events of one topic into gpnip.bronze.<domain>_raw."""
    return (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", BROKERS)
        .option("databricks.serviceCredential", "gpnip_kafka")
        .option("subscribe", f"payment.{domain}")
        .option("startingOffsets", "earliest")
        .option("includeHeaders", "true")
        .load()
        .select(
            F.col("key").cast("string").alias("key"),
            F.col("value").cast("string").alias("value"),
            F.expr("cast(filter(headers, h -> h.key = 'batch')[0].value as string)").alias("batch"),
            "topic", "partition", "offset",
            F.col("timestamp").alias("published_at"),
            F.current_timestamp().alias("_ingested_at"),
        )
        .writeStream
        .option("checkpointLocation", f"{CHECKPOINTS}/{domain}")
        .trigger(availableNow=True)
        .toTable(bronze_table(domain))
    )

# COMMAND ----------

queries = {domain: start_topic(domain) for domain in DOMAINS}

for domain, query in queries.items():
    query.awaitTermination()
    print("loaded", domain)
