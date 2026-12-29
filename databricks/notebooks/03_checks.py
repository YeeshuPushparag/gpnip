# Databricks notebook source
# MAGIC %md
# MAGIC # Checks
# MAGIC Every check counts what is wrong. An ERROR stops the job; a WARN is only stored.

# COMMAND ----------

from pyspark.sql import functions as F

# COMMAND ----------

BRONZE = " UNION ALL ".join(
    f"SELECT value FROM gpnip.bronze.{t}_raw"
    for t in ["authorizations", "clearing", "settlements", "refunds", "disputes", "fraud_signals"]
)

# (level, what must be true, query that counts what is wrong)
CHECKS = [
    ("ERROR", "no masked value in Silver", "SELECT count_if(email = '***') FROM gpnip.silver.customers"),
    ("ERROR", "every event is in Silver once",
     "SELECT count(*) - count(DISTINCT event_id) FROM gpnip.silver.events"),
    ("ERROR", "no event was lost between Bronze and Silver",
     f"""SELECT abs((SELECT count(DISTINCT value) FROM ({BRONZE}))
                  - (SELECT count(*) FROM gpnip.silver.events)
                  - (SELECT count(DISTINCT value) FROM gpnip.silver.events_quarantine))"""),
    ("ERROR", "every purchase is one payment",
     """SELECT abs((SELECT count(*) FROM gpnip.silver.transactions)
                 - (SELECT count(*) FROM gpnip.silver.payments))"""),
    ("ERROR", "every payment is in the fact table once",
     """SELECT abs((SELECT count(*) FROM gpnip.silver.payments)
                 - (SELECT count(DISTINCT transaction_id) FROM gpnip.gold.fact_payments))
               + (SELECT count(*) - count(DISTINCT transaction_id) FROM gpnip.gold.fact_payments)"""),
    ("ERROR", "captured + reversed is not more than authorized",
     """SELECT count(*) FROM gpnip.silver.payments
        WHERE captured_amount + reversed_amount > authorized_amount"""),
    ("ERROR", "refunded + charged back is not more than captured",
     """SELECT count(*) FROM gpnip.silver.payments
        WHERE refunded_amount + charged_back_amount > coalesce(captured_amount, 0)"""),
    ("ERROR", "every currency has a rate",
     "SELECT count(*) FROM gpnip.gold.fact_payments WHERE amount_usd IS NULL"),
    ("ERROR", "daily totals equal the fact table",
     """SELECT CAST((SELECT sum(settled_usd) FROM gpnip.gold.daily_summary)
                 <> (SELECT sum(settled_usd) FROM gpnip.gold.fact_payments
                     WHERE is_approved IS NOT NULL) AS INT)"""),
    ("ERROR", "every payment has one fraud score",
     """SELECT (SELECT count(*) FROM gpnip.silver.transactions AS t
                LEFT ANTI JOIN gpnip.gold.payment_risk AS r ON t.transaction_id = r.transaction_id)
             + (SELECT count(*) - count(DISTINCT transaction_id) FROM gpnip.gold.payment_risk)"""),
    ("WARN", "no broken events in quarantine",
     "SELECT count(*) FROM gpnip.silver.events_quarantine"),
    ("WARN", "every payment has events",
     "SELECT count(*) FROM gpnip.silver.payments WHERE payment_status = 'NO_EVENTS'"),
]

# COMMAND ----------

results = [(level, name, int(spark.sql(query).first()[0])) for level, name, query in CHECKS]

for level, name, wrong in results:
    print(f"{'ok' if wrong == 0 else level:6} {wrong:6}  {name}")

# COMMAND ----------

(
    spark.createDataFrame(results, "level string, check_name string, wrong_rows long")
    .withColumn("passed", F.col("wrong_rows") == 0)
    .withColumn("checked_at", F.current_timestamp())
    .write.mode("append").saveAsTable("gpnip.monitoring.check_results")
)

# COMMAND ----------

failed = [name for level, name, wrong in results if level == "ERROR" and wrong > 0]

if failed:
    raise Exception(f"{len(failed)} checks failed: {failed}")

print("all important checks passed")
