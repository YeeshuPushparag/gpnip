# Databricks notebook source
# MAGIC %md
# MAGIC # Gold: payments
# MAGIC The centre of the star schema: one row per payment, amounts in US dollars.

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE TABLE gpnip.gold.fact_payments
# MAGIC CLUSTER BY (payment_date)
# MAGIC COMMENT 'One row per payment, amounts in US dollars'
# MAGIC AS
# MAGIC WITH converted AS (
# MAGIC   SELECT
# MAGIC     p.*,
# MAGIC     CAST(p.transaction_timestamp AS DATE)                               AS payment_date,
# MAGIC     CAST(p.amount * c.usd_rate AS DECIMAL(18,2))                        AS amount_usd,
# MAGIC     CAST(coalesce(p.settled_amount, 0) * c.usd_rate AS DECIMAL(18,2))   AS settled_usd,
# MAGIC     CAST(p.refunded_amount * c.usd_rate AS DECIMAL(18,2))               AS refunded_usd,
# MAGIC     CAST(p.charged_back_amount * c.usd_rate AS DECIMAL(18,2))           AS charged_back_usd
# MAGIC   FROM gpnip.silver.payments AS p
# MAGIC   LEFT JOIN gpnip.reference.currencies AS c ON p.currency_code = c.currency_code
# MAGIC )
# MAGIC SELECT
# MAGIC   transaction_id,
# MAGIC   payment_date, transaction_timestamp,
# MAGIC   customer_id, card_id, merchant_id, issuer_id, acquirer_id,
# MAGIC   channel, is_cross_border,
# MAGIC   payment_status, response_code, was_challenged,
# MAGIC   CASE
# MAGIC     WHEN payment_status IN ('NO_EVENTS', 'IN_PROGRESS') THEN NULL
# MAGIC     ELSE payment_status <> 'DECLINED'
# MAGIC   END                                                   AS is_approved,
# MAGIC   currency_code, amount,
# MAGIC   amount_usd, settled_usd, refunded_usd, charged_back_usd,
# MAGIC   settled_usd - refunded_usd - charged_back_usd         AS net_usd,
# MAGIC   date_diff(settled_at, transaction_timestamp)          AS days_to_settle,
# MAGIC   disputes, dispute_status, fraud_score
# MAGIC FROM converted;

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT count(*)                     AS payments,
# MAGIC        count_if(is_approved)        AS approved,
# MAGIC        count_if(NOT is_approved)    AS declined,
# MAGIC        count_if(is_approved IS NULL) AS unknown,
# MAGIC        sum(settled_usd)             AS settled_usd,
# MAGIC        sum(refunded_usd)            AS refunded_usd,
# MAGIC        sum(charged_back_usd)        AS charged_back_usd,
# MAGIC        sum(net_usd)                 AS net_usd
# MAGIC FROM gpnip.gold.fact_payments;

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT count_if(c.customer_id IS NULL) AS no_customer,
# MAGIC        count_if(k.card_id     IS NULL) AS no_card,
# MAGIC        count_if(m.merchant_id IS NULL) AS no_merchant,
# MAGIC        count_if(d.date        IS NULL) AS no_date
# MAGIC FROM gpnip.gold.fact_payments AS f
# MAGIC LEFT JOIN gpnip.gold.dim_customer AS c ON f.customer_id  = c.customer_id
# MAGIC LEFT JOIN gpnip.gold.dim_card     AS k ON f.card_id      = k.card_id
# MAGIC LEFT JOIN gpnip.gold.dim_merchant AS m ON f.merchant_id  = m.merchant_id
# MAGIC LEFT JOIN gpnip.gold.dim_date     AS d ON f.payment_date = d.date;
