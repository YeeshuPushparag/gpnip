# Databricks notebook source
# MAGIC %md
# MAGIC # Gold: dimensions
# MAGIC The small tables to filter and group by, without personal details.

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE TABLE gpnip.gold.dim_customer
# MAGIC COMMENT 'Customers for analysis, without personal details'
# MAGIC AS SELECT
# MAGIC   customer_id, city, country, country_code,
# MAGIC   customer_segment, customer_status,
# MAGIC   CAST(created_at AS DATE) AS customer_since
# MAGIC FROM gpnip.silver.customers;

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE TABLE gpnip.gold.dim_card
# MAGIC COMMENT 'Cards for analysis, without the card token'
# MAGIC AS SELECT
# MAGIC   card_id, customer_id, issuer_id, card_brand, card_type, card_status,
# MAGIC   issuing_country_code,
# MAGIC   make_date(expiry_year, expiry_month, 1) AS expiry_month
# MAGIC FROM gpnip.silver.cards;
# MAGIC
# MAGIC CREATE OR REPLACE TABLE gpnip.gold.dim_merchant
# MAGIC COMMENT 'Merchants for analysis'
# MAGIC AS SELECT
# MAGIC   merchant_id, merchant_name, merchant_category, merchant_category_code,
# MAGIC   city, country, country_code, currency_code, acquirer_id, merchant_status
# MAGIC FROM gpnip.silver.merchants;

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE TABLE gpnip.gold.dim_date
# MAGIC COMMENT 'One row per day'
# MAGIC AS SELECT
# MAGIC   day                         AS date,
# MAGIC   year(day)                   AS year,
# MAGIC   quarter(day)                AS quarter,
# MAGIC   month(day)                  AS month,
# MAGIC   date_format(day, 'MMMM')    AS month_name,
# MAGIC   weekofyear(day)             AS week,
# MAGIC   date_format(day, 'EEEE')    AS day_name,
# MAGIC   dayofweek(day) IN (1, 7)    AS is_weekend
# MAGIC FROM (
# MAGIC   SELECT explode(sequence(DATE'2024-01-01', DATE'2028-12-31')) AS day
# MAGIC );

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE TABLE gpnip.reference.currencies (
# MAGIC   currency_code STRING NOT NULL,
# MAGIC   currency_name STRING NOT NULL,
# MAGIC   usd_rate      DECIMAL(12,6) NOT NULL COMMENT 'US dollars for 1 unit. Fixed example rate, not a live one'
# MAGIC )
# MAGIC COMMENT 'Currencies used by the payments, with a fixed rate to US dollars';
# MAGIC
# MAGIC INSERT INTO gpnip.reference.currencies VALUES
# MAGIC   ('USD', 'US dollar',        1.000000),
# MAGIC   ('EUR', 'Euro',             1.100000),
# MAGIC   ('GBP', 'Pound sterling',   1.300000),
# MAGIC   ('SGD', 'Singapore dollar', 0.750000),
# MAGIC   ('INR', 'Indian rupee',     0.012000);

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT 'dim_customer' AS table_name, count(*) AS row_count FROM gpnip.gold.dim_customer
# MAGIC UNION ALL SELECT 'dim_card',     count(*) FROM gpnip.gold.dim_card
# MAGIC UNION ALL SELECT 'dim_merchant', count(*) FROM gpnip.gold.dim_merchant
# MAGIC UNION ALL SELECT 'dim_date',     count(*) FROM gpnip.gold.dim_date;
