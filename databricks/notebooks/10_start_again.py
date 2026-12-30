# Databricks notebook source
# MAGIC %md
# MAGIC # Start again with new data
# MAGIC Empties every table that is filled from S3, and forgets what the streams have read. Only for a new set of
# MAGIC customers and payments. The fraud models, the results of the checks and the permissions stay.
# MAGIC
# MAGIC The tables are emptied, not dropped: `RESTORE TABLE ... TO VERSION AS OF ...` brings one back for 7 days.
# MAGIC The tables of the pipeline `gpnip_live` need a full refresh of the pipeline afterwards.

# COMMAND ----------

import os
import sys

# The shared functions are in databricks/src.
sys.path.append(os.path.abspath("../src"))
from lakehouse.topics import DOMAINS, bronze_table

# COMMAND ----------

SENTENCE = "empty all tables"

dbutils.widgets.text("confirm", "", f"Write: {SENTENCE}")
confirmed = dbutils.widgets.get("confirm").strip().lower() == SENTENCE

# COMMAND ----------

REFERENCE = ["customers", "cards", "merchants", "terminals"]

EMPTY = [
    *(f"gpnip.bronze.{name}_raw" for name in [*REFERENCE, "transactions"]),
    *(bronze_table(domain) for domain in DOMAINS),
    *(f"gpnip.silver.{name}" for name in REFERENCE),
    "gpnip.silver.transactions", "gpnip.silver.events", "gpnip.silver.events_quarantine",
    "gpnip.silver.events_replayed", "gpnip.silver.payments",
    "gpnip.ml.payment_features", "gpnip.ml.fraud_labels",
    "gpnip.gold.fact_payments", "gpnip.gold.payment_risk",
]

# Made again by their notebooks 03_customer_changes, 05_security and 11_analyst_app. A decision about a
# payment that is gone means nothing, and its table cannot be emptied: it only takes new rows.
DROP = [
    "gpnip.bronze.customer_changes", "gpnip.security.customer_contacts", "gpnip.security.tag_rule_test",
    "gpnip.review.fraud_decisions",
]

CHECKPOINTS = ["/Volumes/gpnip/bronze/checkpoints", "/Volumes/gpnip/silver/checkpoints"]

# COMMAND ----------

existing = [table for table in EMPTY + DROP if spark.catalog.tableExists(table)]

for table in existing:
    print(f"{'drop ' if table in DROP else 'empty'}  {table:42} {spark.table(table).count():>12,} rows")

for place in CHECKPOINTS:
    print(f"clear  {place:42} {len(dbutils.fs.ls(place)):>12,} folders")

# COMMAND ----------

if not confirmed:
    dbutils.notebook.exit(f"Nothing was changed. To do it, write '{SENTENCE}' into the box at the top and run all again")

for table in existing:
    spark.sql(f"DROP TABLE {table}" if table in DROP else f"TRUNCATE TABLE {table}")
    print("done", table)

# Last: a run that stops before this can simply be started again.
for place in CHECKPOINTS:
    for item in dbutils.fs.ls(place):
        dbutils.fs.rm(item.path, True)

    print("done", place)

# COMMAND ----------

# A notebook keeps what was typed. Without this, the next run would empty everything again.
dbutils.widgets.remove("confirm")
