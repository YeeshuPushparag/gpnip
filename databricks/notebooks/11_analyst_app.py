# Databricks notebook source
# MAGIC %md
# MAGIC # The analyst's app
# MAGIC Makes the table for the decisions and gives the app the rights it needs, and no more. The job
# MAGIC `gpnip_app_rights` runs it each time before Jenkins starts the app. Made to be run again.

# COMMAND ----------

from databricks.sdk import WorkspaceClient

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE SCHEMA IF NOT EXISTS gpnip.review
# MAGIC COMMENT 'What fraud analysts decided';
# MAGIC
# MAGIC -- appendOnly: Delta itself refuses to change or delete a decision.
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.review.fraud_decisions (
# MAGIC   decision_id    STRING    NOT NULL COMMENT 'One click of the analyst; it can cover several payments',
# MAGIC   transaction_id STRING    NOT NULL,
# MAGIC   fraud_status   STRING    NOT NULL COMMENT 'FRAUD, NOT_FRAUD or UNDER_REVIEW',
# MAGIC   comment        STRING    NOT NULL,
# MAGIC   decided_by     STRING    NOT NULL,
# MAGIC   decided_at     TIMESTAMP NOT NULL,
# MAGIC   model_decision STRING    COMMENT 'What the fraud model said at that moment',
# MAGIC   risk_score     DOUBLE,
# MAGIC   model_version  INT
# MAGIC )
# MAGIC TBLPROPERTIES (delta.appendOnly = true)
# MAGIC COMMENT 'Every decision of an analyst. A new opinion is a new row';
# MAGIC
# MAGIC CREATE OR REPLACE VIEW gpnip.review.fraud_status
# MAGIC COMMENT 'The newest decision for each payment'
# MAGIC AS
# MAGIC SELECT transaction_id, fraud_status, comment, decided_by, decided_at
# MAGIC FROM gpnip.review.fraud_decisions
# MAGIC QUALIFY row_number() OVER (PARTITION BY transaction_id ORDER BY decided_at DESC, decision_id) = 1;

# COMMAND ----------

# MAGIC %sql
# MAGIC -- A mask on a table looks at who asks the warehouse. In the app that is always the app, so it says for whom it
# MAGIC -- asks. The function reads the customers with its owner's rights and gives one of them at a time.
# MAGIC CREATE OR REPLACE FUNCTION gpnip.security.cardholder(id STRING, who STRING)
# MAGIC RETURNS TABLE (name STRING, email STRING)
# MAGIC COMMENT 'Name and email of one customer for people who may see them, *** for everyone else'
# MAGIC RETURN
# MAGIC   SELECT
# MAGIC     CASE WHEN a.user_name IS NULL THEN '***' ELSE concat_ws(' ', c.first_name, c.last_name) END,
# MAGIC     CASE WHEN a.user_name IS NULL THEN '***' ELSE c.email END
# MAGIC   FROM gpnip.silver.customers AS c
# MAGIC   LEFT JOIN gpnip.security.access_list AS a
# MAGIC     ON a.user_name = cardholder.who AND a.sees_personal_data AND a.country_code IN ('*', c.country_code)
# MAGIC   WHERE c.customer_id = cardholder.id;

# COMMAND ----------

dbutils.widgets.text("app", "gpnip-analyst")
app = WorkspaceClient().apps.get(dbutils.widgets.get("app"))
login = app.service_principal_client_id

# Not the customers themselves (silver.customers), only the function above, and not the true answers (ml.fraud_labels).
READ = [
    "gold.fact_payments", "gold.payment_risk", "gold.dim_customer", "gold.dim_card", "gold.dim_merchant",
    "gold.issuer_performance",
    "silver.events", "ml.payment_features",
    "realtime.events", "realtime.purchases", "realtime.fraud_alerts",
    "review.fraud_decisions", "review.fraud_status",
]

spark.sql(f"GRANT USE CATALOG ON CATALOG gpnip TO `{login}`")

for schema in sorted({name.split(".")[0] for name in READ}):
    spark.sql(f"GRANT USE SCHEMA ON SCHEMA gpnip.{schema} TO `{login}`")

for name in READ:
    spark.sql(f"GRANT SELECT ON TABLE gpnip.{name} TO `{login}`")
    print("may read ", name)

spark.sql(f"GRANT USE SCHEMA ON SCHEMA gpnip.security TO `{login}`")
spark.sql(f"GRANT EXECUTE ON FUNCTION gpnip.security.cardholder TO `{login}`")
print("may ask    security.cardholder")

spark.sql(f"GRANT MODIFY ON TABLE gpnip.review.fraud_decisions TO `{login}`")
print("may add to review.fraud_decisions")
