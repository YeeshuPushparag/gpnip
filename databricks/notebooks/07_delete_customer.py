# Databricks notebook source
# MAGIC %md
# MAGIC # Delete one customer
# MAGIC Removes a person from every table with the tag `personal_data`. Old files go with `VACUUM`, by default after 7 days.
# MAGIC The customer's line in the S3 file has to be removed at the source.

# COMMAND ----------

import re

# COMMAND ----------

dbutils.widgets.text("customer_id", "")
CUSTOMER = dbutils.widgets.get("customer_id").strip()

if not re.fullmatch(r"cust-\d{9}", CUSTOMER):
    raise ValueError("Give one customer id, for example cust-000000003")

tables = [
    f"gpnip.{row.schema_name}.{row.table_name}"
    for row in spark.sql("""
        SELECT DISTINCT schema_name, table_name
        FROM gpnip.information_schema.column_tags
        WHERE tag_name = 'personal_data'
        ORDER BY schema_name, table_name
    """).collect()
]

def rows_of(table):
    return spark.sql(f"SELECT count(*) FROM {table} WHERE customer_id = '{CUSTOMER}'").first()[0]

problems = []

for table in tables:
    try:
        before = rows_of(table)
        spark.sql(f"DELETE FROM {table} WHERE customer_id = '{CUSTOMER}'")
        spark.sql(f"REORG TABLE {table} APPLY (PURGE)")
        print(f"{table:40} before {before}   after {rows_of(table)}")
    except Exception as error:
        problems.append(table)
        print(f"{table:40} PROBLEM: {str(error)[:250]}")

if problems:
    raise Exception(f"The customer may still be in: {problems}")

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT 'now' AS version, count(*) AS found
# MAGIC FROM gpnip.silver.customers WHERE customer_id = :customer_id
# MAGIC UNION ALL
# MAGIC SELECT 'one hour ago', count(*)
# MAGIC FROM gpnip.silver.customers TIMESTAMP AS OF current_timestamp() - INTERVAL 1 HOUR
# MAGIC WHERE customer_id = :customer_id;

# COMMAND ----------

# A notebook keeps what was typed. Without this, the next run would delete the same customer again.
dbutils.widgets.remove("customer_id")
