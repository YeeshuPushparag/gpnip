# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "5"
# ///
# MAGIC %md
# MAGIC # Fraud model: scores
# MAGIC The champion scores every payment that it has not scored yet: OK, CHALLENGE (ask for an OTP) or BLOCK.

# COMMAND ----------

import os
import sys

import mlflow

# The shared functions are in databricks/src.
sys.path.append(os.path.abspath("../../src"))
from lakehouse.fraud import CHAMPION, MODEL, prepare, scores

# COMMAND ----------

mlflow.set_registry_uri("databricks-uc")
champion = mlflow.MlflowClient().get_model_version_by_alias(MODEL, CHAMPION)
version = int(champion.version)
block, challenge = float(champion.tags["block_from"]), float(champion.tags["challenge_from"])

print(f"Champion: version {version}, block from {block}, challenge from {challenge}")

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.gold.payment_risk (
# MAGIC   transaction_id   STRING NOT NULL,
# MAGIC   payment_date     DATE,
# MAGIC   risk_score       DOUBLE    COMMENT '0 is safe, 1 is fraud',
# MAGIC   decision         STRING    COMMENT 'OK, CHALLENGE (ask for an OTP) or BLOCK',
# MAGIC   used_in_training BOOLEAN   COMMENT 'True: the model already learned from this payment',
# MAGIC   model_version    INT,
# MAGIC   scored_at        TIMESTAMP,
# MAGIC   CONSTRAINT payment_risk_pk PRIMARY KEY (transaction_id)
# MAGIC )
# MAGIC COMMENT 'Fraud score of the model for every payment';

# COMMAND ----------

new = spark.sql(f"""
    SELECT f.*
    FROM gpnip.ml.payment_features AS f
    LEFT ANTI JOIN gpnip.gold.payment_risk AS r
      ON f.transaction_id = r.transaction_id AND r.model_version = {version}
""").toPandas()

if new.empty:
    print("Nothing new to score")
else:
    model = mlflow.sklearn.load_model(f"models:/{MODEL}/{version}")
    new["risk_score"] = scores(model, prepare(new))
    spark.createDataFrame(new[["transaction_id", "risk_score"]]).createOrReplaceTempView("new_scores")

    spark.sql(f"""
        MERGE INTO gpnip.gold.payment_risk AS t
        USING (
          SELECT
            f.transaction_id,
            CAST(f.transaction_timestamp AS DATE) AS payment_date,
            n.risk_score,
            CASE
              WHEN n.risk_score >= {block}     THEN 'BLOCK'
              WHEN n.risk_score >= {challenge} THEN 'CHALLENGE'
              ELSE 'OK'
            END                                   AS decision,
            f.transaction_timestamp < TIMESTAMP '{champion.tags["learned_until"]}' AS used_in_training,
            {version}                             AS model_version,
            current_timestamp()                   AS scored_at
          FROM new_scores AS n
          JOIN gpnip.ml.payment_features AS f ON n.transaction_id = f.transaction_id
        ) AS s
        ON t.transaction_id = s.transaction_id
        WHEN MATCHED THEN UPDATE SET *
        WHEN NOT MATCHED THEN INSERT *
    """)
    print(f"Scored {len(new):,} payments with version {version}")

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT decision, count(*) AS payments, max(scored_at) AS last_scored
# MAGIC FROM gpnip.gold.payment_risk
# MAGIC GROUP BY decision
# MAGIC ORDER BY payments;
