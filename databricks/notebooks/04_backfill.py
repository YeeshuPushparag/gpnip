# Databricks notebook source
# MAGIC %md
# MAGIC # Backfill
# MAGIC Loads the events of one batch (`2`) or a range (`1-9`) from S3 into Bronze once more, for example after
# MAGIC a table was damaged. New files need no backfill: the daily job finds them by itself.

# COMMAND ----------

import os
import sys

# The shared functions are in databricks/src.
sys.path.append(os.path.abspath("../src"))
from lakehouse.batches import batch_files
from lakehouse.topics import DOMAINS, bronze_table

# COMMAND ----------

dbutils.widgets.text("batch", "", "Batch or range, like 2 or 1-9")
dbutils.widgets.text("data_bucket", "")
BUCKET = dbutils.widgets.get("data_bucket").strip()

if not BUCKET:
    raise ValueError("No data_bucket given. The job sends it; by hand, fill in the box at the top")

files = ", ".join(f"'{name}'" for name in batch_files(dbutils.widgets.get("batch")))
print(files)

# COMMAND ----------

SOURCE = f"s3://{BUCKET}/historical"
total = 0

for domain in DOMAINS:
    result = spark.sql(f"""
        COPY INTO {bronze_table(domain)}
        FROM (
          SELECT
            get_json_object(value, '$.transaction_id') AS key,
            value,
            CAST(CAST(regexp_extract(_metadata.file_name, 'batch-([0-9]+)', 1) AS INT) AS STRING) AS batch,
            'payment.{domain}'                         AS topic,
            CAST(NULL AS INT)                          AS partition,
            CAST(NULL AS BIGINT)                       AS offset,
            _metadata.file_modification_time           AS published_at,
            current_timestamp()                        AS _ingested_at
          FROM '{SOURCE}/{domain}/'
        )
        FILEFORMAT = TEXT
        FILES = ({files})
    """).first()

    total += result.num_inserted_rows
    print(f"{domain:15} {result.num_inserted_rows:9,} rows")

print(f"{'total':15} {total:9,} rows")
