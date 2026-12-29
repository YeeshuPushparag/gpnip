# Databricks notebook source
# MAGIC %md
# MAGIC # Fraud model: labels
# MAGIC Loads the true answers from S3. Only for training and testing the model, never for Silver or Gold.

# COMMAND ----------

from databricks.sdk import WorkspaceClient

# COMMAND ----------

dbutils.widgets.text("data_bucket", "")
BUCKET = dbutils.widgets.get("data_bucket").strip()

if not BUCKET:
    raise ValueError("No data_bucket given. The job sends it; by hand, fill in the box at the top")

LABELS = f"s3://{BUCKET}/labels"

# COMMAND ----------

w = WorkspaceClient()

if "gpnip_labels" not in [location.name for location in w.external_locations.list()]:
    w.external_locations.create(
        name="gpnip_labels",
        url=LABELS,
        credential_name="gpnip_s3",
        read_only=True,
        comment="The true fraud answers. Only for training and testing the model",
    )

# COMMAND ----------

(
    spark.read
    .schema("transaction_id string, is_fraud boolean, fraud_scenario string, fraud_case_id string")
    .json(LABELS)
    .write.mode("overwrite")
    .saveAsTable("gpnip.ml.fraud_labels")
)

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT coalesce(fraud_scenario, 'normal payment') AS kind,
# MAGIC        count(*)                                   AS payments,
# MAGIC        count(DISTINCT fraud_case_id)              AS attacks
# MAGIC FROM gpnip.ml.fraud_labels
# MAGIC GROUP BY ALL
# MAGIC ORDER BY payments DESC;
