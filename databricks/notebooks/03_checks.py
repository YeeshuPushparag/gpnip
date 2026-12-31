# Databricks notebook source
# MAGIC %md
# MAGIC # Checks
# MAGIC Every check counts what is wrong. An ERROR stops the job; a WARN is only stored, and an alert reports it.
# MAGIC The service levels (SLA) are WARN checks too.

# COMMAND ----------

import os
import sys

from pyspark.sql import functions as F

# The shared functions are in databricks/src.
sys.path.append(os.path.abspath("../src"))
from lakehouse.sla import judge

# COMMAND ----------

# When this run of the job started. By hand there is no start, so two service levels are not measured.
dbutils.widgets.text("job_start", "")
START = dbutils.widgets.get("job_start").strip()

# COMMAND ----------

BRONZE = " UNION ALL ".join(
    f"SELECT struct(key, value) AS message FROM gpnip.bronze.{t}_raw"
    for t in ["authorizations", "clearing", "settlements", "refunds", "disputes", "fraud_signals"]
)

# (level, what must be true, query that counts what is wrong)
CHECKS = [
    ("ERROR", "no masked value in Silver", "SELECT count_if(email = '***') FROM gpnip.silver.customers"),
    ("ERROR", "every event is in Silver once",
     "SELECT count(*) - count(DISTINCT event_id) FROM gpnip.silver.events"),
    ("ERROR", "no event was lost between Bronze and Silver",
     f"""SELECT abs((SELECT count(DISTINCT message) FROM ({BRONZE}))
                  - (SELECT count(*) FROM gpnip.silver.events)
                  - (SELECT count(DISTINCT struct(key, value)) FROM gpnip.silver.events_quarantine))"""),
    ("ERROR", "every purchase is one payment",
     """SELECT abs((SELECT count(*) FROM gpnip.silver.transactions)
                 - (SELECT count(*) FROM gpnip.silver.payments))"""),
    ("ERROR", "every payment is in the fact table once",
     """SELECT abs((SELECT count(*) FROM gpnip.silver.payments)
                 - (SELECT count(DISTINCT transaction_id) FROM gpnip.gold.fact_payments))
               + (SELECT count(*) - count(DISTINCT transaction_id) FROM gpnip.gold.fact_payments)"""),
    ("ERROR", "every settlement reached its payment",
     """SELECT count(*) FROM gpnip.silver.events AS e
        JOIN gpnip.silver.payments AS p ON e.transaction_id = p.transaction_id
        WHERE e.event_type = 'SETTLEMENT_COMPLETED' AND p.payment_status <> 'SETTLED'"""),
    ("ERROR", "the fact table knows the newest status",
     """SELECT count(*) FROM gpnip.silver.payments AS p
        JOIN gpnip.gold.fact_payments AS f ON p.transaction_id = f.transaction_id
        WHERE p.payment_status <> f.payment_status OR p.disputes <> f.disputes"""),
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
    ("WARN", "no broken event waits for a repair",
     "SELECT count(*) FROM gpnip.monitoring.broken_events WHERE status = 'waiting'"),
    ("WARN", "every payment has events",
     "SELECT count(*) FROM gpnip.silver.payments WHERE payment_status = 'NO_EVENTS'"),
]

# COMMAND ----------

def number(query, **values):
    return spark.sql(query, args=values).first()[0]


service_levels = judge({
    "results are ready after the start of the daily job": number("""
        SELECT (unix_timestamp() - unix_timestamp(CAST(:start AS TIMESTAMP))) / 60
    """, start=START) if START else None,
    "a new event is in Silver after it was published": number("""
        SELECT max(unix_timestamp(_ingested_at) - unix_timestamp(published_at)) / 3600
        FROM gpnip.silver.events
        WHERE _ingested_at >= CAST(:start AS TIMESTAMP)
    """, start=START) if START else None,
    "a live event reaches Databricks": number("""
        -- 95 of 100 minutes: when the stream starts or a deployment restarts it, a few minutes are slower.
        SELECT percentile(average_delay_seconds, 0.95)
        FROM gpnip.realtime.payments_per_minute
        WHERE minute > (SELECT max(minute) FROM gpnip.realtime.payments_per_minute) - INTERVAL 2 HOURS
    """),
    "broken events that wait for a repair": number("""
        SELECT 100 * (SELECT count(*) FROM gpnip.monitoring.broken_events WHERE status = 'waiting')
             / nullif((SELECT count(*) FROM gpnip.silver.events), 0)
    """),
})

(
    spark.createDataFrame(
        service_levels, "name string, measured double, target double, unit string, met boolean")
    .withColumn("measured_at", F.current_timestamp())
    .write.mode("append").saveAsTable("gpnip.monitoring.sla_results")
)

# COMMAND ----------

results = [(level, name, int(spark.sql(query).first()[0])) for level, name, query in CHECKS]
results += [("WARN", f"SLA: {name}", int(not met)) for name, _, _, _, met in service_levels]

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
