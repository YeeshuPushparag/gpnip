# Databricks notebook source
# MAGIC %md
# MAGIC # Bronze: files from S3
# MAGIC Loads new files of the reference data, the purchases and the events with Auto Loader. It remembers
# MAGIC which files it has read, so every run loads only the new ones.

# COMMAND ----------

import os
import sys

from pyspark.sql import functions as F

# The shared functions are in databricks/src.
sys.path.append(os.path.abspath("../../src"))
from lakehouse.topics import DOMAINS, bronze_table

# COMMAND ----------

dbutils.widgets.text("data_bucket", "")
BUCKET = dbutils.widgets.get("data_bucket").strip()

if not BUCKET:
    raise ValueError("No data_bucket given. The job sends it; by hand, fill in the box at the top")

SOURCE = f"s3://{BUCKET}/historical"
CHECKPOINTS = "/Volumes/gpnip/bronze/checkpoints"

# COMMAND ----------

def start_loading(name):
    """Start loading the new files of one S3 folder into gpnip.bronze.<name>_raw."""
    checkpoint = f"{CHECKPOINTS}/{name}"

    return (
        spark.readStream.format("cloudFiles")
        .option("cloudFiles.format", "json")
        .option("cloudFiles.schemaLocation", checkpoint)
        .load(f"{SOURCE}/{name}/")
        .withColumn("_source_file", F.col("_metadata.file_path"))
        .withColumn("_ingested_at", F.current_timestamp())
        .writeStream
        .option("checkpointLocation", checkpoint)
        .option("mergeSchema", "true")
        .trigger(availableNow=True)
        .toTable(f"gpnip.bronze.{name}_raw")
    )

# COMMAND ----------

def start_events(domain):
    """Start loading the new event files of one S3 folder.

    Every line stays exactly as it arrived (format text, not json), so a broken line is kept and
    Silver puts it into quarantine. One file can hold payments of several batches, so the batch
    comes from the transaction id. Only Kafka has partitions and offsets.
    """
    return (
        spark.readStream.format("cloudFiles")
        .option("cloudFiles.format", "text")
        .schema("value STRING")
        .load(f"{SOURCE}/{domain}/")
        .select(
            F.get_json_object("value", "$.transaction_id").alias("key"),
            "value",
            F.regexp_extract("value", "txn-b0*([0-9]+)-", 1).alias("batch"),
            F.lit(f"payment.{domain}").alias("topic"),
            F.lit(None).cast("int").alias("partition"),
            F.lit(None).cast("bigint").alias("offset"),
            F.col("_metadata.file_modification_time").alias("published_at"),
            F.current_timestamp().alias("_ingested_at"),
        )
        .writeStream
        .option("checkpointLocation", f"{CHECKPOINTS}/events/{domain}")
        .trigger(availableNow=True)
        .toTable(bronze_table(domain))
    )

# COMMAND ----------

FILES = ["customers", "cards", "merchants", "terminals", "transactions"]

queries = {name: start_loading(name) for name in FILES}
queries |= {domain: start_events(domain) for domain in DOMAINS}

for name, query in queries.items():
    query.awaitTermination()
    print("loaded", name)
