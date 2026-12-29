# Databricks notebook source
# MAGIC %md
# MAGIC # Fraud model: features
# MAGIC The clues for every payment, only from this payment and earlier ones of the same card.

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE TABLE gpnip.ml.payment_features
# MAGIC COMMENT 'One row per payment: only what was known when it was made'
# MAGIC AS
# MAGIC SELECT
# MAGIC   transaction_id,
# MAGIC   transaction_timestamp,
# MAGIC
# MAGIC   -- The payment itself
# MAGIC   CAST(amount AS DOUBLE)                                        AS amount,
# MAGIC   merchant_category,
# MAGIC   channel,
# MAGIC   is_cross_border,
# MAGIC   hour(transaction_timestamp)                                   AS hour_of_day,
# MAGIC
# MAGIC   -- The card in the last hour, this payment included
# MAGIC   count(*)                             OVER last_hour           AS payments_1h,
# MAGIC   size(collect_set(merchant_id)        OVER last_hour)          AS merchants_1h,
# MAGIC   CAST(sum(amount)                     OVER last_hour AS DOUBLE) AS amount_1h,
# MAGIC   CAST(min(amount)                     OVER last_hour AS DOUBLE) AS smallest_1h,
# MAGIC
# MAGIC   -- The card at this same shop in the last 15 minutes
# MAGIC   count(*)                             OVER same_shop_15m       AS same_shop_15m,
# MAGIC
# MAGIC   -- The card's countries in the last 2 hours
# MAGIC   size(collect_set(merchant_country_code) OVER last_2_hours)    AS countries_2h,
# MAGIC
# MAGIC   -- How long the card was quiet before this payment
# MAGIC   (unix_micros(transaction_timestamp)
# MAGIC     - unix_micros(lag(transaction_timestamp) OVER card_history)) / 60000000 AS minutes_since_last
# MAGIC FROM gpnip.silver.transactions
# MAGIC WINDOW
# MAGIC   card_history  AS (PARTITION BY card_id ORDER BY transaction_timestamp),
# MAGIC   last_hour     AS (PARTITION BY card_id ORDER BY transaction_timestamp
# MAGIC                     RANGE BETWEEN INTERVAL 1 HOUR PRECEDING AND CURRENT ROW),
# MAGIC   last_2_hours  AS (PARTITION BY card_id ORDER BY transaction_timestamp
# MAGIC                     RANGE BETWEEN INTERVAL 2 HOURS PRECEDING AND CURRENT ROW),
# MAGIC   same_shop_15m AS (PARTITION BY card_id, merchant_id ORDER BY transaction_timestamp
# MAGIC                     RANGE BETWEEN INTERVAL 15 MINUTES PRECEDING AND CURRENT ROW);

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT count(*) AS payments, max(payments_1h) AS most_in_one_hour
# MAGIC FROM gpnip.ml.payment_features;
