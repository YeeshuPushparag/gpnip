# Databricks notebook source
# MAGIC %md
# MAGIC # Bronze: changes of customers
# MAGIC A small change feed, made on purpose: moves, upgrades, deletions and one change that arrives late.
# MAGIC Run by hand; not part of the daily job.

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.bronze.customer_changes
# MAGIC COMMENT 'Every change of a customer: created, changed or deleted'
# MAGIC AS
# MAGIC SELECT
# MAGIC   customer_id, first_name, last_name, email, phone,
# MAGIC   city, country, country_code, customer_segment, customer_status,
# MAGIC   'INSERT'   AS operation,
# MAGIC   created_at AS changed_at
# MAGIC FROM gpnip.silver.customers;

# COMMAND ----------

# MAGIC %sql
# MAGIC MERGE INTO gpnip.bronze.customer_changes AS t
# MAGIC USING (
# MAGIC   WITH chosen AS (
# MAGIC     SELECT *, row_number() OVER (ORDER BY customer_id) AS n
# MAGIC     FROM gpnip.silver.customers
# MAGIC     WHERE country_code = 'IN'
# MAGIC       AND customer_segment = 'STANDARD'
# MAGIC       AND customer_status = 'ACTIVE'
# MAGIC       AND created_at < TIMESTAMP'2026-09-01'
# MAGIC   )
# MAGIC   SELECT
# MAGIC     customer_id, first_name, last_name, email, phone,
# MAGIC     CASE WHEN n <= 100 THEN 'Berlin'  ELSE city         END AS city,
# MAGIC     CASE WHEN n <= 100 THEN 'Germany' ELSE country      END AS country,
# MAGIC     CASE WHEN n <= 100 THEN 'DE'      ELSE country_code END AS country_code,
# MAGIC     CASE WHEN n BETWEEN 101 AND 150 THEN 'PREMIUM' ELSE customer_segment END AS customer_segment,
# MAGIC     customer_status,
# MAGIC     CASE WHEN n > 150 THEN 'DELETE' ELSE 'UPDATE' END AS operation,
# MAGIC     CASE
# MAGIC       WHEN n <= 100 THEN TIMESTAMP'2026-11-10'
# MAGIC       WHEN n <= 150 THEN TIMESTAMP'2026-11-20'
# MAGIC       ELSE               TIMESTAMP'2026-12-01'
# MAGIC     END AS changed_at
# MAGIC   FROM chosen
# MAGIC   WHERE n <= 160
# MAGIC     -- Only once: after a customer is deleted, the numbers n would mean other people.
# MAGIC     AND NOT EXISTS (SELECT 1 FROM gpnip.bronze.customer_changes WHERE operation = 'DELETE')
# MAGIC ) AS s
# MAGIC ON  t.customer_id = s.customer_id
# MAGIC AND t.changed_at  = s.changed_at
# MAGIC AND t.operation   = s.operation
# MAGIC WHEN NOT MATCHED THEN INSERT *;

# COMMAND ----------

# MAGIC %sql
# MAGIC MERGE INTO gpnip.bronze.customer_changes AS t
# MAGIC USING (
# MAGIC   SELECT
# MAGIC     customer_id, first_name, last_name, email, phone,
# MAGIC     'Mumbai' AS city, country, country_code, customer_segment, customer_status,
# MAGIC     'UPDATE' AS operation,
# MAGIC     TIMESTAMP'2026-10-15' AS changed_at
# MAGIC   FROM gpnip.silver.customers
# MAGIC   WHERE customer_id = 'cust-000000012'
# MAGIC ) AS s
# MAGIC ON  t.customer_id = s.customer_id
# MAGIC AND t.changed_at  = s.changed_at
# MAGIC AND t.operation   = s.operation
# MAGIC WHEN NOT MATCHED THEN INSERT *;

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT operation, CAST(changed_at AS DATE) AS day, country, customer_segment, count(*) AS changes
# MAGIC FROM gpnip.bronze.customer_changes
# MAGIC WHERE operation <> 'INSERT'
# MAGIC GROUP BY ALL
# MAGIC ORDER BY day;
