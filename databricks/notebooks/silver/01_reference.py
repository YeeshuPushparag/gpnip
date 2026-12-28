# Databricks notebook source
# MAGIC %md
# MAGIC # Silver: reference data
# MAGIC Customers, cards, merchants and terminals: one row per key, with proper types.

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.silver.customers (
# MAGIC   customer_id      STRING NOT NULL,
# MAGIC   first_name       STRING,
# MAGIC   last_name        STRING,
# MAGIC   email            STRING,
# MAGIC   phone            STRING,
# MAGIC   city             STRING,
# MAGIC   country          STRING,
# MAGIC   country_code     STRING,
# MAGIC   customer_segment STRING,
# MAGIC   customer_status  STRING,
# MAGIC   created_at       TIMESTAMP,
# MAGIC   _ingested_at     TIMESTAMP,
# MAGIC   CONSTRAINT customers_pk PRIMARY KEY (customer_id)
# MAGIC )
# MAGIC COMMENT 'One row per customer, with the latest values';

# COMMAND ----------

# MAGIC %sql
# MAGIC MERGE INTO gpnip.silver.customers AS t
# MAGIC USING (
# MAGIC   SELECT
# MAGIC     customer_id, first_name, last_name, lower(email) AS email, phone,
# MAGIC     city, country, upper(country_code) AS country_code,
# MAGIC     customer_segment, customer_status,
# MAGIC     try_cast(created_at AS TIMESTAMP) AS created_at,
# MAGIC     _ingested_at
# MAGIC   FROM gpnip.bronze.customers_raw
# MAGIC   WHERE customer_id IS NOT NULL
# MAGIC   QUALIFY row_number() OVER (PARTITION BY customer_id ORDER BY _ingested_at DESC) = 1
# MAGIC ) AS s
# MAGIC ON t.customer_id = s.customer_id
# MAGIC WHEN MATCHED AND s._ingested_at > t._ingested_at THEN UPDATE SET *
# MAGIC WHEN NOT MATCHED THEN INSERT *;

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.silver.cards (
# MAGIC   card_id              STRING NOT NULL,
# MAGIC   card_token           STRING,
# MAGIC   customer_id          STRING,
# MAGIC   issuer_id            STRING,
# MAGIC   card_brand           STRING,
# MAGIC   card_type            STRING,
# MAGIC   card_status          STRING,
# MAGIC   expiry_month         INT,
# MAGIC   expiry_year          INT,
# MAGIC   billing_country_code STRING,
# MAGIC   issuing_country_code STRING,
# MAGIC   _ingested_at         TIMESTAMP,
# MAGIC   CONSTRAINT cards_pk PRIMARY KEY (card_id),
# MAGIC   CONSTRAINT cards_customer_fk FOREIGN KEY (customer_id) REFERENCES gpnip.silver.customers
# MAGIC )
# MAGIC COMMENT 'One row per card';
# MAGIC
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.silver.merchants (
# MAGIC   merchant_id            STRING NOT NULL,
# MAGIC   merchant_name          STRING,
# MAGIC   merchant_category      STRING,
# MAGIC   merchant_category_code STRING,
# MAGIC   city                   STRING,
# MAGIC   country                STRING,
# MAGIC   country_code           STRING,
# MAGIC   currency_code          STRING,
# MAGIC   acquirer_id            STRING,
# MAGIC   gateway_id             STRING,
# MAGIC   merchant_status        STRING,
# MAGIC   created_at             TIMESTAMP,
# MAGIC   _ingested_at           TIMESTAMP,
# MAGIC   CONSTRAINT merchants_pk PRIMARY KEY (merchant_id)
# MAGIC )
# MAGIC COMMENT 'One row per merchant';
# MAGIC
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.silver.terminals (
# MAGIC   terminal_id     STRING NOT NULL,
# MAGIC   merchant_id     STRING,
# MAGIC   terminal_type   STRING,
# MAGIC   terminal_status STRING,
# MAGIC   city            STRING,
# MAGIC   country_code    STRING,
# MAGIC   acquirer_id     STRING,
# MAGIC   gateway_id      STRING,
# MAGIC   _ingested_at    TIMESTAMP,
# MAGIC   CONSTRAINT terminals_pk PRIMARY KEY (terminal_id),
# MAGIC   CONSTRAINT terminals_merchant_fk FOREIGN KEY (merchant_id) REFERENCES gpnip.silver.merchants
# MAGIC )
# MAGIC COMMENT 'One row per terminal';

# COMMAND ----------

def load_reference(name, key):
    """Upsert the newest row per key from Bronze into Silver, using Silver's types."""
    target = f"gpnip.silver.{name}"

    columns = ", ".join(
        f"try_cast({c.name} AS {c.dataType.simpleString()}) AS {c.name}"
        for c in spark.table(target).schema
    )

    result = spark.sql(f"""
        MERGE INTO {target} AS t
        USING (
          SELECT {columns}
          FROM gpnip.bronze.{name}_raw
          WHERE {key} IS NOT NULL
          QUALIFY row_number() OVER (PARTITION BY {key} ORDER BY _ingested_at DESC) = 1
        ) AS s
        ON t.{key} = s.{key}
        WHEN MATCHED AND s._ingested_at > t._ingested_at THEN UPDATE SET *
        WHEN NOT MATCHED THEN INSERT *
    """).first()

    print(f"{name:10} inserted {result.num_inserted_rows:4}   updated {result.num_updated_rows:4}")


load_reference("cards", "card_id")
load_reference("merchants", "merchant_id")
load_reference("terminals", "terminal_id")

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT 'cards'      AS check_name, count(*) AS result FROM gpnip.silver.cards
# MAGIC UNION ALL
# MAGIC SELECT 'merchants', count(*) FROM gpnip.silver.merchants
# MAGIC UNION ALL
# MAGIC SELECT 'terminals', count(*) FROM gpnip.silver.terminals
# MAGIC UNION ALL
# MAGIC SELECT 'cards with a bad expiry', count(*) FROM gpnip.silver.cards
# MAGIC WHERE expiry_month IS NULL OR expiry_month NOT BETWEEN 1 AND 12 OR expiry_year IS NULL
# MAGIC UNION ALL
# MAGIC SELECT 'cards without a customer', count(*)
# MAGIC FROM gpnip.silver.cards c LEFT ANTI JOIN gpnip.silver.customers k ON c.customer_id = k.customer_id
# MAGIC UNION ALL
# MAGIC SELECT 'terminals without a merchant', count(*)
# MAGIC FROM gpnip.silver.terminals t LEFT ANTI JOIN gpnip.silver.merchants m ON t.merchant_id = m.merchant_id;
