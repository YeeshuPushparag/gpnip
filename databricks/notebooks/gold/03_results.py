# Databricks notebook source
# MAGIC %md
# MAGIC # Gold: results
# MAGIC The common answers, calculated once for the dashboards.

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE TABLE gpnip.gold.daily_summary
# MAGIC COMMENT 'One row per day, also for days without payments'
# MAGIC AS
# MAGIC SELECT
# MAGIC   d.date, d.day_name, d.is_weekend,
# MAGIC   count(f.transaction_id)               AS payments,
# MAGIC   count_if(f.is_approved)               AS approved,
# MAGIC   round(100 * count_if(f.is_approved) / nullif(count(f.transaction_id), 0), 2) AS approval_percent,
# MAGIC   count_if(f.fraud_score IS NOT NULL)   AS flagged,
# MAGIC   coalesce(sum(f.settled_usd), 0)       AS settled_usd,
# MAGIC   coalesce(sum(f.refunded_usd), 0)      AS refunded_usd,
# MAGIC   coalesce(sum(f.charged_back_usd), 0)  AS charged_back_usd,
# MAGIC   coalesce(sum(f.net_usd), 0)           AS net_usd
# MAGIC FROM gpnip.gold.dim_date AS d
# MAGIC LEFT JOIN gpnip.gold.fact_payments AS f
# MAGIC   ON d.date = f.payment_date AND f.is_approved IS NOT NULL
# MAGIC WHERE d.date BETWEEN (SELECT min(payment_date) FROM gpnip.gold.fact_payments)
# MAGIC                  AND (SELECT max(payment_date) FROM gpnip.gold.fact_payments)
# MAGIC GROUP BY d.date, d.day_name, d.is_weekend;

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE TABLE gpnip.gold.merchant_performance
# MAGIC COMMENT 'One row per merchant'
# MAGIC AS
# MAGIC SELECT
# MAGIC   m.merchant_id, m.merchant_name, m.merchant_category, m.country,
# MAGIC   count(f.transaction_id)               AS payments,
# MAGIC   round(100 * count_if(f.is_approved) / nullif(count(f.transaction_id), 0), 2) AS approval_percent,
# MAGIC   coalesce(sum(f.settled_usd), 0)       AS settled_usd,
# MAGIC   coalesce(sum(f.net_usd), 0)           AS net_usd,
# MAGIC   coalesce(sum(f.disputes), 0)          AS disputes,
# MAGIC   round(100 * sum(f.charged_back_usd) / nullif(sum(f.settled_usd), 0), 2) AS charged_back_percent
# MAGIC FROM gpnip.gold.dim_merchant AS m
# MAGIC LEFT JOIN gpnip.gold.fact_payments AS f
# MAGIC   ON m.merchant_id = f.merchant_id AND f.is_approved IS NOT NULL
# MAGIC GROUP BY ALL;

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE TABLE gpnip.gold.issuer_performance
# MAGIC COMMENT 'One row per issuing bank, with the reasons for declined payments'
# MAGIC AS
# MAGIC SELECT
# MAGIC   issuer_id,
# MAGIC   count(*)                                           AS payments,
# MAGIC   count_if(is_approved)                              AS approved,
# MAGIC   round(100 * count_if(is_approved) / count(*), 2)   AS approval_percent,
# MAGIC   count_if(response_code = '61')                     AS declined_over_limit,
# MAGIC   count_if(response_code = '62')                     AS declined_restricted_card,
# MAGIC   count_if(response_code = '59')                     AS declined_suspected_fraud,
# MAGIC   count_if(response_code = '05')                     AS declined_authentication
# MAGIC FROM gpnip.gold.fact_payments
# MAGIC WHERE is_approved IS NOT NULL
# MAGIC GROUP BY issuer_id;

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT 'fact_payments' AS source, count(*) AS payments, sum(settled_usd) AS settled_usd
# MAGIC FROM gpnip.gold.fact_payments WHERE is_approved IS NOT NULL
# MAGIC UNION ALL
# MAGIC SELECT 'daily_summary', sum(payments), sum(settled_usd) FROM gpnip.gold.daily_summary
# MAGIC UNION ALL
# MAGIC SELECT 'merchant_performance', sum(payments), sum(settled_usd) FROM gpnip.gold.merchant_performance
# MAGIC UNION ALL
# MAGIC SELECT 'issuer_performance', sum(payments), NULL FROM gpnip.gold.issuer_performance;
