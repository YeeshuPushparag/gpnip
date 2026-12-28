# Databricks notebook source
# MAGIC %md
# MAGIC # Security
# MAGIC Permissions, masks, the row filter, tags and codes. Made to be run again.
# MAGIC Deleting a customer is a notebook of its own, `07_delete_customer`.

# COMMAND ----------

import secrets as generator

from databricks.sdk import WorkspaceClient

# COMMAND ----------

# MAGIC %sql
# MAGIC GRANT USE CATALOG ON CATALOG gpnip TO `account users`;
# MAGIC GRANT USE SCHEMA, SELECT ON SCHEMA gpnip.gold TO `account users`;

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE SCHEMA IF NOT EXISTS gpnip.security
# MAGIC COMMENT 'Who may see what, and the rules for masks and filters';
# MAGIC
# MAGIC CREATE OR REPLACE TABLE gpnip.security.access_list
# MAGIC COMMENT 'One row per person. A person who is not in the list sees no personal data'
# MAGIC AS
# MAGIC SELECT current_user() AS user_name, true AS sees_personal_data, '*' AS country_code
# MAGIC UNION ALL
# MAGIC SELECT 'analyst.de@example.test', false, 'DE';

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE FUNCTION gpnip.security.mask_text(value STRING, who STRING)
# MAGIC RETURNS STRING
# MAGIC COMMENT 'The real value for people who may see personal data, *** for everyone else'
# MAGIC RETURN CASE
# MAGIC   WHEN EXISTS (
# MAGIC     SELECT 1 FROM gpnip.security.access_list AS a
# MAGIC     WHERE a.user_name = who AND a.sees_personal_data
# MAGIC   ) THEN value
# MAGIC   ELSE '***'
# MAGIC END;

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.security.customer_contacts
# MAGIC COMMENT 'Customer contact details for people, protected by a row filter and masks'
# MAGIC AS
# MAGIC SELECT customer_id, first_name, last_name, email, phone, city, country, country_code
# MAGIC FROM gpnip.silver.customers;
# MAGIC
# MAGIC CREATE OR REPLACE FUNCTION gpnip.security.mask_personal(value STRING)
# MAGIC RETURNS STRING
# MAGIC RETURN gpnip.security.mask_text(value, current_user());
# MAGIC
# MAGIC CREATE OR REPLACE FUNCTION gpnip.security.may_see_country(row_country STRING)
# MAGIC RETURNS BOOLEAN
# MAGIC RETURN EXISTS (
# MAGIC   SELECT 1 FROM gpnip.security.access_list AS a
# MAGIC   WHERE a.user_name = current_user() AND a.country_code IN ('*', row_country)
# MAGIC );
# MAGIC
# MAGIC ALTER TABLE gpnip.security.customer_contacts SET ROW FILTER gpnip.security.may_see_country ON (country_code);
# MAGIC ALTER TABLE gpnip.security.customer_contacts ALTER COLUMN first_name SET MASK gpnip.security.mask_personal;
# MAGIC ALTER TABLE gpnip.security.customer_contacts ALTER COLUMN last_name  SET MASK gpnip.security.mask_personal;
# MAGIC ALTER TABLE gpnip.security.customer_contacts ALTER COLUMN email      SET MASK gpnip.security.mask_personal;
# MAGIC ALTER TABLE gpnip.security.customer_contacts ALTER COLUMN phone      SET MASK gpnip.security.mask_personal;

# COMMAND ----------

w = WorkspaceClient()

if "gpnip" not in [scope.name for scope in w.secrets.list_scopes()]:
    w.secrets.create_scope("gpnip")

if "hash_key" not in [secret.key for secret in w.secrets.list_secrets("gpnip")]:
    w.secrets.put_secret("gpnip", "hash_key", string_value=generator.token_hex(32))

print(dbutils.secrets.get("gpnip", "hash_key"))

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE TABLE gpnip.security.customer_codes
# MAGIC COMMENT 'A fixed code instead of the email, for counting and joining'
# MAGIC AS
# MAGIC SELECT
# MAGIC   customer_id,
# MAGIC   sha2(concat(secret('gpnip', 'hash_key'), lower(trim(email))), 256) AS email_code
# MAGIC FROM gpnip.silver.customers;

# COMMAND ----------

# The tag may exist already; every other problem still stops the notebook.
try:
    spark.sql("CREATE GOVERNED TAG personal_data DESCRIPTION 'Column holds personal data' VALUES ('yes')")
except Exception as error:
    if "exist" not in str(error).lower():
        raise
    print("the tag personal_data exists already")

# COMMAND ----------

TABLES = [
    "bronze.customers_raw",
    "bronze.customer_changes",
    "silver.customers",
    "silver.customer_history",
    "security.customer_contacts",
]
COLUMNS = ["first_name", "last_name", "email", "phone"]

for table in TABLES:
    for column in COLUMNS:
        spark.sql(f"SET TAG ON COLUMN gpnip.{table}.{column} personal_data = yes")

spark.sql("SET TAG ON COLUMN gpnip.security.customer_codes.email_code personal_data = yes")

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE TABLE IF NOT EXISTS gpnip.security.tag_rule_test
# MAGIC COMMENT 'Only for trying a rule that works by tag'
# MAGIC AS
# MAGIC SELECT customer_id, email, phone, country
# MAGIC FROM gpnip.silver.customers
# MAGIC LIMIT 5;
# MAGIC
# MAGIC SET TAG ON COLUMN gpnip.security.tag_rule_test.email personal_data = yes;
# MAGIC SET TAG ON COLUMN gpnip.security.tag_rule_test.phone personal_data = yes;
# MAGIC
# MAGIC CREATE OR REPLACE FUNCTION gpnip.security.hide(value STRING)
# MAGIC RETURNS STRING
# MAGIC RETURN '***';
# MAGIC
# MAGIC CREATE OR REPLACE POLICY hide_personal_data
# MAGIC ON TABLE gpnip.security.tag_rule_test
# MAGIC COLUMN MASK gpnip.security.hide
# MAGIC TO `account users`
# MAGIC FOR TABLES
# MAGIC MATCH COLUMNS has_tag_value('personal_data', 'yes') AS personal
# MAGIC ON COLUMN personal;

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT schema_name, table_name, count(*) AS columns, array_join(sort_array(collect_list(column_name)), ', ') AS names
# MAGIC FROM gpnip.information_schema.column_tags
# MAGIC WHERE tag_name = 'personal_data'
# MAGIC GROUP BY schema_name, table_name
# MAGIC ORDER BY schema_name, table_name;
