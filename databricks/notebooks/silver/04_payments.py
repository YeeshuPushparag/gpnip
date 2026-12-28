# Databricks notebook source
# MAGIC %md
# MAGIC # Silver: payments
# MAGIC One row per payment with its whole life. Rebuilt completely on every run.

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE TEMP VIEW payment_steps AS
# MAGIC WITH steps AS (
# MAGIC   SELECT
# MAGIC     transaction_id,
# MAGIC     count_if(event_type = 'AUTHORIZATION_APPROVED') > 0            AS is_approved,
# MAGIC     count_if(event_type = 'AUTHORIZATION_DECLINED') > 0            AS is_declined,
# MAGIC     count_if(event_type = 'AUTHENTICATION_CHALLENGE_REQUESTED') > 0 AS was_challenged,
# MAGIC     max(payload:response_code::STRING)                             AS response_code,
# MAGIC     sum(payload:requested_amount::DECIMAL(18,3))
# MAGIC       FILTER (WHERE event_type = 'AUTHORIZATION_APPROVED')         AS authorized_amount,
# MAGIC     sum(payload:capture_amount::DECIMAL(18,3))                     AS captured_amount,
# MAGIC     sum(payload:clearing_amount::DECIMAL(18,3))                    AS cleared_amount,
# MAGIC     sum(payload:settlement_amount::DECIMAL(18,3))                  AS settled_amount,
# MAGIC     max(event_timestamp)
# MAGIC       FILTER (WHERE event_type = 'SETTLEMENT_COMPLETED')           AS settled_at
# MAGIC   FROM gpnip.silver.events
# MAGIC   GROUP BY transaction_id
# MAGIC )
# MAGIC SELECT
# MAGIC   t.*,
# MAGIC   CASE
# MAGIC     WHEN s.transaction_id IS NULL      THEN 'NO_EVENTS'
# MAGIC     WHEN s.is_declined                 THEN 'DECLINED'
# MAGIC     WHEN s.settled_amount IS NOT NULL  THEN 'SETTLED'
# MAGIC     WHEN s.cleared_amount IS NOT NULL  THEN 'CLEARED'
# MAGIC     WHEN s.captured_amount IS NOT NULL THEN 'CAPTURED'
# MAGIC     WHEN s.is_approved                 THEN 'AUTHORIZED'
# MAGIC     ELSE 'IN_PROGRESS'
# MAGIC   END AS payment_status,
# MAGIC   s.was_challenged, s.response_code,
# MAGIC   s.authorized_amount, s.captured_amount, s.cleared_amount, s.settled_amount, s.settled_at
# MAGIC FROM gpnip.silver.transactions AS t
# MAGIC LEFT JOIN steps AS s ON t.transaction_id = s.transaction_id;

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE TABLE gpnip.silver.payments
# MAGIC COMMENT 'One row per payment with its whole life: status, amounts, refunds, disputes, fraud score'
# MAGIC AS
# MAGIC WITH linked AS (
# MAGIC   SELECT
# MAGIC     payload:original_transaction_id::STRING                     AS payment_id,
# MAGIC     sum(payload:reversal_amount::DECIMAL(18,3))
# MAGIC       FILTER (WHERE event_type = 'REVERSAL_COMPLETED')          AS reversed_amount,
# MAGIC     sum(payload:refund_amount::DECIMAL(18,3))
# MAGIC       FILTER (WHERE event_type = 'REFUND_COMPLETED')            AS refunded_amount,
# MAGIC     count_if(event_type = 'DISPUTE_OPENED')                     AS disputes,
# MAGIC     max_by(payload:dispute_status::STRING, event_timestamp)
# MAGIC       FILTER (WHERE payload:dispute_status::STRING IS NOT NULL) AS dispute_status,
# MAGIC     sum(payload:disputed_amount::DECIMAL(18,3))
# MAGIC       FILTER (WHERE event_type = 'CHARGEBACK_COMPLETED')        AS charged_back_amount,
# MAGIC     max(payload:risk_score::INT)
# MAGIC       FILTER (WHERE event_type = 'FRAUD_SIGNAL_RAISED')         AS fraud_score
# MAGIC   FROM gpnip.silver.events
# MAGIC   WHERE payload:original_transaction_id::STRING IS NOT NULL
# MAGIC   GROUP BY ALL
# MAGIC )
# MAGIC SELECT
# MAGIC   p.*,
# MAGIC   coalesce(l.reversed_amount, 0)     AS reversed_amount,
# MAGIC   coalesce(l.refunded_amount, 0)     AS refunded_amount,
# MAGIC   coalesce(l.disputes, 0)            AS disputes,
# MAGIC   l.dispute_status,
# MAGIC   coalesce(l.charged_back_amount, 0) AS charged_back_amount,
# MAGIC   l.fraud_score,
# MAGIC   coalesce(p.settled_amount, 0)
# MAGIC     - coalesce(l.refunded_amount, 0)
# MAGIC     - coalesce(l.charged_back_amount, 0) AS net_amount
# MAGIC FROM payment_steps AS p
# MAGIC LEFT JOIN linked AS l ON p.transaction_id = l.payment_id;

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT count(*)                       AS payments,
# MAGIC        count_if(refunded_amount > 0)  AS refunded,
# MAGIC        count_if(reversed_amount > 0)  AS reversed,
# MAGIC        count_if(disputes > 0)         AS disputed,
# MAGIC        count_if(charged_back_amount > 0) AS charged_back,
# MAGIC        count_if(fraud_score IS NOT NULL) AS flagged
# MAGIC FROM gpnip.silver.payments;

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT count_if(captured_amount + reversed_amount > authorized_amount)       AS captured_too_much,
# MAGIC        count_if(refunded_amount + charged_back_amount > captured_amount)     AS returned_too_much,
# MAGIC        count_if(net_amount < 0)                                              AS negative_net
# MAGIC FROM gpnip.silver.payments;
