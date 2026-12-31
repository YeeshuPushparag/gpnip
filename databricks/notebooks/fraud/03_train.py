# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "5"
# ///
# MAGIC %md
# MAGIC # Fraud model: training
# MAGIC Trains on the oldest payments, chooses the limits on the next ones and tests on the newest.
# MAGIC The new model becomes the champion only if it beats the present one on the same test payments.
# MAGIC It learns from the decisions of the analysts (the app `gpnip-analyst`). The test always uses the true answers.

# COMMAND ----------

import os
import sys

import mlflow
from mlflow.exceptions import MlflowException
from mlflow.models import infer_signature

# The shared functions are in databricks/src.
sys.path.append(os.path.abspath("../../src"))
from lakehouse.fraud import (
    CHAMPION, FEATURES, MODEL, SETTINGS,
    answers, choose_limits, is_better, measure, new_model, prepare, scores, split_by_source,
)

# COMMAND ----------

mlflow.set_registry_uri("databricks-uc")
# A place of its own, because a deployment replaces the folder of this notebook.
mlflow.set_experiment(f"/Users/{spark.sql('SELECT current_user()').first()[0]}/gpnip_fraud_model")
client = mlflow.MlflowClient()

# COMMAND ----------

# Before the first use of the app, or after 10_start_again, there are no decisions.
if spark.catalog.tableExists("gpnip.review.fraud_decisions"):
    decisions = spark.table("gpnip.review.fraud_status").select("transaction_id", "fraud_status")
else:
    decisions = spark.createDataFrame([], "transaction_id STRING, fraud_status STRING")

decisions.createOrReplaceTempView("decisions")

payments = prepare(spark.sql("""
    SELECT f.*, l.is_fraud, d.fraud_status, p.fraud_score IS NOT NULL AS flagged_by_rules
    FROM gpnip.ml.payment_features AS f
    JOIN gpnip.ml.fraud_labels     AS l ON f.transaction_id = l.transaction_id
    JOIN gpnip.silver.payments     AS p ON f.transaction_id = p.transaction_id
    LEFT JOIN decisions            AS d ON f.transaction_id = d.transaction_id
""").toPandas())
payments["answer"], payments["decided"] = answers(payments)

train, check, test, learned_until = split_by_source(payments)

for name, part in {"train": train, "check": check, "test": test}.items():
    print(f"{name:6} {len(part):9,} payments   {part['is_fraud'].sum():6,} frauds   "
          f"{part['decided'].sum():5,} decided by a person   "
          f"{part['transaction_timestamp'].min():%d %b} to {part['transaction_timestamp'].max():%d %b}")

# COMMAND ----------

with mlflow.start_run(run_name="gradient_boosting") as run:
    model = new_model().fit(train[FEATURES], train["answer"])

    # The limits come from the check part, never from the test part.
    block, challenge = choose_limits(check["answer"], scores(model, check))
    results = measure(test["is_fraud"], scores(model, test), block, challenge)
    results["decisions_used"] = int(train["decided"].sum() + check["decided"].sum())

    rules = test["flagged_by_rules"]
    results["rules_precision"] = float(test["is_fraud"][rules].mean())
    results["rules_recall"] = float(rules[test["is_fraud"]].mean())

    example = train[FEATURES].head(5)
    mlflow.log_params(SETTINGS | {"block_from": round(block, 4), "challenge_from": round(challenge, 4)})
    mlflow.log_metrics(results)
    logged = mlflow.sklearn.log_model(
        model, name="model",
        signature=infer_signature(example, model.predict_proba(example)),
        input_example=example,
        pyfunc_predict_fn="predict_proba",
    )

for name, value in results.items():
    print(f"{name:20} {value:.3f}")

# COMMAND ----------

try:
    champion = client.get_model_version_by_alias(MODEL, CHAMPION)
except MlflowException as error:
    # Any other problem must stop here, or it would look like "there is no champion yet".
    if error.error_code not in ("RESOURCE_DOES_NOT_EXIST", "NOT_FOUND"):
        raise
    champion = None

old = None

if champion:
    old = measure(
        test["is_fraud"],
        scores(mlflow.sklearn.load_model(f"models:/{MODEL}/{champion.version}"), test),
        float(champion.tags["block_from"]), float(champion.tags["challenge_from"]),
    )
    print(f"champion, version {champion.version}: average precision {old['average_precision']:.4f}")

print(f"new model:           average precision {results['average_precision']:.4f}")

# COMMAND ----------

if is_better(results, old):
    version = mlflow.register_model(logged.model_uri, MODEL)

    for tag, value in {
        "block_from": f"{block:.4f}",
        "challenge_from": f"{challenge:.4f}",
        # Scoring marks the payments before these moments as learned already.
        **{f"learned_until_{source}": f"{moment:%Y-%m-%d %H:%M:%S}" for source, moment in learned_until.items()},
    }.items():
        client.set_model_version_tag(MODEL, version.version, tag, value)

    # Last, so the daily job never sees a champion without its limits.
    client.set_registered_model_alias(MODEL, CHAMPION, version.version)
    print(f"Version {version.version} is the new champion")
else:
    print(f"Version {champion.version} stays the champion. The new model is kept in MLflow only")
