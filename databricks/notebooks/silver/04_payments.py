# Databricks notebook source
# MAGIC %md
# MAGIC # Silver: payments
# MAGIC One row per payment with its whole life. Only payments with something new are calculated: a new event, for
# MAGIC example a settlement after three days, or the purchase itself.

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.silver.payments (
# MAGIC   transaction_id            STRING NOT NULL,
# MAGIC   batch                     INT,
# MAGIC   transaction_timestamp     TIMESTAMP,
# MAGIC   customer_id               STRING,
# MAGIC   card_id                   STRING,
# MAGIC   merchant_id               STRING,
# MAGIC   terminal_id               STRING,
# MAGIC   issuer_id                 STRING,
# MAGIC   acquirer_id               STRING,
# MAGIC   gateway_id                STRING,
# MAGIC   amount                    DECIMAL(18,3),
# MAGIC   currency_code             STRING,
# MAGIC   channel                   STRING,
# MAGIC   transaction_type          STRING,
# MAGIC   merchant_category         STRING,
# MAGIC   merchant_category_code    STRING,
# MAGIC   merchant_country_code     STRING,
# MAGIC   card_issuing_country_code STRING,
# MAGIC   is_cross_border           BOOLEAN,
# MAGIC   _ingested_at              TIMESTAMP,
# MAGIC   payment_status            STRING,
# MAGIC   was_challenged            BOOLEAN,
# MAGIC   response_code             STRING,
# MAGIC   authorized_amount         DECIMAL(28,3),
# MAGIC   captured_amount           DECIMAL(28,3),
# MAGIC   cleared_amount            DECIMAL(28,3),
# MAGIC   settled_amount            DECIMAL(28,3),
# MAGIC   settled_at                TIMESTAMP,
# MAGIC   reversed_amount           DECIMAL(28,3),
# MAGIC   refunded_amount           DECIMAL(28,3),
# MAGIC   disputes                  BIGINT,
# MAGIC   dispute_status            STRING,
# MAGIC   charged_back_amount       DECIMAL(28,3),
# MAGIC   fraud_score               INT,
# MAGIC   net_amount                DECIMAL(30,3)
# MAGIC )
# MAGIC COMMENT 'One row per payment with its whole life: status, amounts, refunds, disputes, fraud score';

# COMMAND ----------

# Gold reads the changes of this table, and Delta writes them down only from this moment on.
properties = {row.key: row.value for row in spark.sql("SHOW TBLPROPERTIES gpnip.silver.payments").collect()}

if properties.get("delta.enableChangeDataFeed") != "true":
    spark.sql("ALTER TABLE gpnip.silver.payments SET TBLPROPERTIES (delta.enableChangeDataFeed = true)")

# COMMAND ----------

# A changed payment is calculated completely, from all its events, so their order does not matter.
def save_payments(batch, batch_id):
    batch.createOrReplaceTempView("changed")

    batch.sparkSession.sql("""
    MERGE INTO gpnip.silver.payments AS t
    USING (
      WITH ids AS (
        SELECT DISTINCT payment_id FROM changed
      ),
      related AS (
        SELECT
          coalesce(payload:original_transaction_id::STRING, transaction_id) AS payment_id,
          payload:original_transaction_id::STRING IS NULL                   AS own,
          event_type, event_timestamp, payload
        FROM gpnip.silver.events
      ),
      steps AS (
        SELECT
          r.payment_id,
          count_if(own) > 0                                                 AS has_events,
          count_if(own AND event_type = 'AUTHORIZATION_APPROVED') > 0       AS is_approved,
          count_if(own AND event_type = 'AUTHORIZATION_DECLINED') > 0       AS is_declined,
          count_if(own AND event_type = 'AUTHENTICATION_CHALLENGE_REQUESTED') > 0 AS was_challenged,
          max(payload:response_code::STRING) FILTER (WHERE own)             AS response_code,
          sum(payload:requested_amount::DECIMAL(18,3))
            FILTER (WHERE own AND event_type = 'AUTHORIZATION_APPROVED')    AS authorized_amount,
          sum(payload:capture_amount::DECIMAL(18,3))    FILTER (WHERE own)  AS captured_amount,
          sum(payload:clearing_amount::DECIMAL(18,3))   FILTER (WHERE own)  AS cleared_amount,
          sum(payload:settlement_amount::DECIMAL(18,3)) FILTER (WHERE own)  AS settled_amount,
          max(event_timestamp)
            FILTER (WHERE own AND event_type = 'SETTLEMENT_COMPLETED')      AS settled_at,
          sum(payload:reversal_amount::DECIMAL(18,3))
            FILTER (WHERE event_type = 'REVERSAL_COMPLETED')                AS reversed_amount,
          sum(payload:refund_amount::DECIMAL(18,3))
            FILTER (WHERE event_type = 'REFUND_COMPLETED')                  AS refunded_amount,
          count_if(event_type = 'DISPUTE_OPENED')                           AS disputes,
          max_by(payload:dispute_status::STRING, event_timestamp)
            FILTER (WHERE payload:dispute_status::STRING IS NOT NULL)       AS dispute_status,
          sum(payload:disputed_amount::DECIMAL(18,3))
            FILTER (WHERE event_type = 'CHARGEBACK_COMPLETED')              AS charged_back_amount,
          max(payload:risk_score::INT)
            FILTER (WHERE event_type = 'FRAUD_SIGNAL_RAISED')               AS fraud_score
        FROM related AS r
        LEFT SEMI JOIN ids AS i ON r.payment_id = i.payment_id
        GROUP BY r.payment_id
      )
      SELECT
        p.*,
        CASE
          WHEN s.has_events IS NULL OR NOT s.has_events THEN 'NO_EVENTS'
          WHEN s.is_declined                 THEN 'DECLINED'
          WHEN s.settled_amount IS NOT NULL  THEN 'SETTLED'
          WHEN s.cleared_amount IS NOT NULL  THEN 'CLEARED'
          WHEN s.captured_amount IS NOT NULL THEN 'CAPTURED'
          WHEN s.is_approved                 THEN 'AUTHORIZED'
          ELSE 'IN_PROGRESS'
        END                                AS payment_status,
        s.was_challenged, s.response_code,
        s.authorized_amount, s.captured_amount, s.cleared_amount, s.settled_amount, s.settled_at,
        coalesce(s.reversed_amount, 0)     AS reversed_amount,
        coalesce(s.refunded_amount, 0)     AS refunded_amount,
        coalesce(s.disputes, 0)            AS disputes,
        s.dispute_status,
        coalesce(s.charged_back_amount, 0) AS charged_back_amount,
        s.fraud_score,
        coalesce(s.settled_amount, 0)
          - coalesce(s.refunded_amount, 0)
          - coalesce(s.charged_back_amount, 0) AS net_amount
      FROM gpnip.silver.transactions AS p
      LEFT SEMI JOIN ids AS i ON p.transaction_id = i.payment_id
      LEFT JOIN steps AS s ON p.transaction_id = s.payment_id
    ) AS s
    ON t.transaction_id = s.transaction_id
    WHEN MATCHED THEN UPDATE SET *
    WHEN NOT MATCHED THEN INSERT *
    """)

# COMMAND ----------

# A refund or dispute has an id of its own; original_transaction_id leads back to its payment.
# skipChangeCommits: when a customer is deleted, these streams must not stop.
events = (
    spark.readStream.option("skipChangeCommits", "true").table("gpnip.silver.events")
    .selectExpr("coalesce(payload:original_transaction_id::STRING, transaction_id) AS payment_id")
)
purchases = (
    spark.readStream.option("skipChangeCommits", "true").table("gpnip.silver.transactions")
    .selectExpr("transaction_id AS payment_id")
)

(
    events.union(purchases)
    .writeStream
    .foreachBatch(save_payments)
    .option("checkpointLocation", "/Volumes/gpnip/silver/checkpoints/payments")
    .trigger(availableNow=True)
    .start()
    .awaitTermination()
)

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
