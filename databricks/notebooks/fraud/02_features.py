# Databricks notebook source
# MAGIC %md
# MAGIC # Fraud model: features
# MAGIC The clues for every payment, only from this payment and earlier ones of the same card. Only cards with a
# MAGIC new payment are calculated.

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.ml.payment_features (
# MAGIC   transaction_id        STRING,
# MAGIC   transaction_timestamp TIMESTAMP,
# MAGIC   amount                DOUBLE,
# MAGIC   merchant_category     STRING,
# MAGIC   channel               STRING,
# MAGIC   is_cross_border       BOOLEAN,
# MAGIC   hour_of_day           INT,
# MAGIC   payments_1h           BIGINT  COMMENT 'The card in the last hour, this payment included',
# MAGIC   merchants_1h          INT,
# MAGIC   amount_1h             DOUBLE,
# MAGIC   smallest_1h           DOUBLE,
# MAGIC   same_shop_15m         BIGINT  COMMENT 'The card at this same shop in the last 15 minutes',
# MAGIC   countries_2h          INT     COMMENT 'Countries of the card in the last 2 hours',
# MAGIC   minutes_since_last    DOUBLE  COMMENT 'How long the card was quiet before this payment'
# MAGIC )
# MAGIC COMMENT 'One row per payment: only what was known when it was made';

# COMMAND ----------

# MAGIC %sql
# MAGIC -- Needed for a payment at 00:05: what the card did in the 2 hours before, and its last payment before that.
# MAGIC CREATE OR REPLACE TEMP VIEW new_clues AS
# MAGIC WITH new_cards AS (
# MAGIC   SELECT t.card_id, min(t.transaction_timestamp) AS first_new
# MAGIC   FROM gpnip.silver.transactions AS t
# MAGIC   LEFT ANTI JOIN gpnip.ml.payment_features AS f ON t.transaction_id = f.transaction_id
# MAGIC   GROUP BY t.card_id
# MAGIC ),
# MAGIC card_payments AS (
# MAGIC   SELECT
# MAGIC     t.*,
# MAGIC     n.first_new,
# MAGIC     max(CASE WHEN t.transaction_timestamp < n.first_new THEN t.transaction_timestamp END)
# MAGIC       OVER (PARTITION BY t.card_id) AS last_before
# MAGIC   FROM gpnip.silver.transactions AS t
# MAGIC   JOIN new_cards AS n ON t.card_id = n.card_id
# MAGIC ),
# MAGIC needed AS (
# MAGIC   SELECT *
# MAGIC   FROM card_payments
# MAGIC   WHERE transaction_timestamp >= first_new - INTERVAL 2 HOURS
# MAGIC      OR transaction_timestamp = last_before
# MAGIC ),
# MAGIC clues AS (
# MAGIC   SELECT
# MAGIC     transaction_id,
# MAGIC     transaction_timestamp,
# MAGIC     CAST(amount AS DOUBLE)                                         AS amount,
# MAGIC     merchant_category,
# MAGIC     channel,
# MAGIC     is_cross_border,
# MAGIC     hour(transaction_timestamp)                                    AS hour_of_day,
# MAGIC     count(*)                                OVER last_hour         AS payments_1h,
# MAGIC     size(collect_set(merchant_id)           OVER last_hour)        AS merchants_1h,
# MAGIC     CAST(sum(amount)                        OVER last_hour AS DOUBLE) AS amount_1h,
# MAGIC     CAST(min(amount)                        OVER last_hour AS DOUBLE) AS smallest_1h,
# MAGIC     count(*)                                OVER same_shop_15m     AS same_shop_15m,
# MAGIC     size(collect_set(merchant_country_code) OVER last_2_hours)     AS countries_2h,
# MAGIC     (unix_micros(transaction_timestamp)
# MAGIC       - unix_micros(lag(transaction_timestamp) OVER card_history)) / 60000000 AS minutes_since_last,
# MAGIC     first_new
# MAGIC   FROM needed
# MAGIC   WINDOW
# MAGIC     card_history  AS (PARTITION BY card_id ORDER BY transaction_timestamp),
# MAGIC     last_hour     AS (PARTITION BY card_id ORDER BY transaction_timestamp
# MAGIC                       RANGE BETWEEN INTERVAL 1 HOUR PRECEDING AND CURRENT ROW),
# MAGIC     last_2_hours  AS (PARTITION BY card_id ORDER BY transaction_timestamp
# MAGIC                       RANGE BETWEEN INTERVAL 2 HOURS PRECEDING AND CURRENT ROW),
# MAGIC     same_shop_15m AS (PARTITION BY card_id, merchant_id ORDER BY transaction_timestamp
# MAGIC                       RANGE BETWEEN INTERVAL 15 MINUTES PRECEDING AND CURRENT ROW)
# MAGIC )
# MAGIC SELECT * EXCEPT (first_new)
# MAGIC FROM clues
# MAGIC WHERE transaction_timestamp >= first_new;

# COMMAND ----------

# MAGIC %sql
# MAGIC -- The update is for payments that arrive late: they change the clues of the card's later payments.
# MAGIC MERGE INTO gpnip.ml.payment_features AS t
# MAGIC USING new_clues AS s
# MAGIC ON t.transaction_id = s.transaction_id
# MAGIC WHEN MATCHED THEN UPDATE SET *
# MAGIC WHEN NOT MATCHED THEN INSERT *;

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT count(*) AS payments, max(payments_1h) AS most_in_one_hour
# MAGIC FROM gpnip.ml.payment_features;
