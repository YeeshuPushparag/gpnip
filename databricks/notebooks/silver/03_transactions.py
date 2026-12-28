# Databricks notebook source
# MAGIC %md
# MAGIC # Silver: transactions
# MAGIC One row per purchase, with proper types.

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.silver.transactions (
# MAGIC   transaction_id            STRING NOT NULL,
# MAGIC   batch                     INT NOT NULL,
# MAGIC   transaction_timestamp     TIMESTAMP NOT NULL,
# MAGIC   customer_id               STRING NOT NULL,
# MAGIC   card_id                   STRING NOT NULL,
# MAGIC   merchant_id               STRING NOT NULL,
# MAGIC   terminal_id               STRING,
# MAGIC   issuer_id                 STRING,
# MAGIC   acquirer_id               STRING,
# MAGIC   gateway_id                STRING,
# MAGIC   amount                    DECIMAL(18,3) NOT NULL,
# MAGIC   currency_code             STRING NOT NULL,
# MAGIC   channel                   STRING,
# MAGIC   transaction_type          STRING,
# MAGIC   merchant_category         STRING,
# MAGIC   merchant_category_code    STRING,
# MAGIC   merchant_country_code     STRING,
# MAGIC   card_issuing_country_code STRING,
# MAGIC   is_cross_border           BOOLEAN,
# MAGIC   _ingested_at              TIMESTAMP,
# MAGIC   CONSTRAINT transactions_pk PRIMARY KEY (transaction_id)
# MAGIC )
# MAGIC COMMENT 'One row per purchase';
# MAGIC
# MAGIC ALTER TABLE gpnip.silver.transactions DROP CONSTRAINT IF EXISTS amount_is_positive;
# MAGIC ALTER TABLE gpnip.silver.transactions ADD CONSTRAINT amount_is_positive CHECK (amount > 0);

# COMMAND ----------

def save_transactions(batch, batch_id):
    batch.createOrReplaceTempView("new_transactions")

    batch.sparkSession.sql("""
        MERGE INTO gpnip.silver.transactions AS t
        USING (
          SELECT
            transaction_id,
            CAST(regexp_extract(_source_file, 'batch-([0-9]+)', 1) AS INT) AS batch,
            try_cast(transaction_timestamp AS TIMESTAMP) AS transaction_timestamp,
            customer_id, card_id, merchant_id, terminal_id, issuer_id, acquirer_id, gateway_id,
            CAST(
              try_cast(amount_minor AS DECIMAL(18,0))
              / CAST(power(10, try_cast(currency_exponent AS INT)) AS DECIMAL(6,0))
            AS DECIMAL(18,3)) AS amount,
            currency_code, channel, transaction_type, merchant_category, merchant_category_code,
            merchant_country_code, card_issuing_country_code,
            try_cast(is_cross_border AS BOOLEAN) AS is_cross_border,
            _ingested_at
          FROM new_transactions
          QUALIFY row_number() OVER (PARTITION BY transaction_id ORDER BY _ingested_at) = 1
        ) AS s
        ON t.transaction_id = s.transaction_id
        WHEN NOT MATCHED THEN INSERT *
    """)

# COMMAND ----------

(
    spark.readStream.table("gpnip.bronze.transactions_raw")
    .writeStream
    .foreachBatch(save_transactions)
    .option("checkpointLocation", "/Volumes/gpnip/silver/checkpoints/transactions")
    .trigger(availableNow=True)
    .start()
    .awaitTermination()
)

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT batch,
# MAGIC        count(*)                       AS purchases,
# MAGIC        count(DISTINCT transaction_id) AS different_ids,
# MAGIC        min(amount)                    AS smallest,
# MAGIC        max(amount)                    AS largest
# MAGIC FROM gpnip.silver.transactions
# MAGIC GROUP BY batch
# MAGIC ORDER BY batch;
