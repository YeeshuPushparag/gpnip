# Databricks notebook source
# MAGIC %md
# MAGIC # Bronze: files from S3
# MAGIC Loads new files of the reference data and the purchases with Auto Loader.

# COMMAND ----------

from pyspark.sql import functions as F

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

FILES = ["customers", "cards", "merchants", "terminals", "transactions"]

queries = {name: start_loading(name) for name in FILES}

for name, query in queries.items():
    query.awaitTermination()
    print("loaded", name)
