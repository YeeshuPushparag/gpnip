# Databricks notebook source
# MAGIC %md
# MAGIC # Gold: payments
# MAGIC The centre of the star schema: one row per payment, amounts in US dollars. Reads the Change Data Feed of the
# MAGIC Silver payments, so only changed payments are touched. After a change of the currency rates, delete the table
# MAGIC and the folder `facts` of the checkpoints: the next run then calculates everything.

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.gold.fact_payments (
# MAGIC   transaction_id        STRING,
# MAGIC   payment_date          DATE,
# MAGIC   transaction_timestamp TIMESTAMP,
# MAGIC   customer_id           STRING,
# MAGIC   card_id               STRING,
# MAGIC   merchant_id           STRING,
# MAGIC   issuer_id             STRING,
# MAGIC   acquirer_id           STRING,
# MAGIC   channel               STRING,
# MAGIC   is_cross_border       BOOLEAN,
# MAGIC   payment_status        STRING,
# MAGIC   response_code         STRING,
# MAGIC   was_challenged        BOOLEAN,
# MAGIC   is_approved           BOOLEAN,
# MAGIC   currency_code         STRING,
# MAGIC   amount                DECIMAL(18,3),
# MAGIC   amount_usd            DECIMAL(18,2),
# MAGIC   settled_usd           DECIMAL(18,2),
# MAGIC   refunded_usd          DECIMAL(18,2),
# MAGIC   charged_back_usd      DECIMAL(18,2),
# MAGIC   net_usd               DECIMAL(20,2),
# MAGIC   days_to_settle        INT,
# MAGIC   disputes              BIGINT,
# MAGIC   dispute_status        STRING,
# MAGIC   fraud_score           INT
# MAGIC )
# MAGIC CLUSTER BY (payment_date)
# MAGIC COMMENT 'One row per payment, amounts in US dollars';

# COMMAND ----------

def save_facts(batch, batch_id):
    batch.createOrReplaceTempView("changes")

    batch.sparkSession.sql("""
    MERGE INTO gpnip.gold.fact_payments AS t
    USING (
      WITH latest AS (
        SELECT *
        FROM changes
        WHERE _change_type <> 'update_preimage'
        QUALIFY row_number() OVER (PARTITION BY transaction_id ORDER BY _commit_version DESC) = 1
      ),
      converted AS (
        SELECT
          p.*,
          CAST(p.transaction_timestamp AS DATE)                             AS payment_date,
          CAST(p.amount * c.usd_rate AS DECIMAL(18,2))                      AS amount_usd,
          CAST(coalesce(p.settled_amount, 0) * c.usd_rate AS DECIMAL(18,2)) AS settled_usd,
          CAST(p.refunded_amount * c.usd_rate AS DECIMAL(18,2))             AS refunded_usd,
          CAST(p.charged_back_amount * c.usd_rate AS DECIMAL(18,2))         AS charged_back_usd
        FROM latest AS p
        LEFT JOIN gpnip.reference.currencies AS c ON p.currency_code = c.currency_code
      )
      SELECT
        _change_type,
        transaction_id,
        payment_date, transaction_timestamp,
        customer_id, card_id, merchant_id, issuer_id, acquirer_id,
        channel, is_cross_border,
        payment_status, response_code, was_challenged,
        CASE
          WHEN payment_status IN ('NO_EVENTS', 'IN_PROGRESS') THEN NULL
          ELSE payment_status <> 'DECLINED'
        END                                                AS is_approved,
        currency_code, amount,
        amount_usd, settled_usd, refunded_usd, charged_back_usd,
        settled_usd - refunded_usd - charged_back_usd      AS net_usd,
        date_diff(settled_at, transaction_timestamp)       AS days_to_settle,
        disputes, dispute_status, fraud_score
      FROM converted
    ) AS s
    ON t.transaction_id = s.transaction_id
    WHEN MATCHED AND s._change_type = 'delete' THEN DELETE
    WHEN MATCHED THEN UPDATE SET *
    WHEN NOT MATCHED AND s._change_type <> 'delete' THEN INSERT *
    """)

# COMMAND ----------

# The first run gets the whole table, every later one only what changed since then.
(
    spark.readStream
    .option("readChangeFeed", "true")
    .table("gpnip.silver.payments")
    .writeStream
    .foreachBatch(save_facts)
    .option("checkpointLocation", "/Volumes/gpnip/silver/checkpoints/facts")
    .trigger(availableNow=True)
    .start()
    .awaitTermination()
)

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
