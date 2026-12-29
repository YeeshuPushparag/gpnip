# Databricks notebook source
# MAGIC %md
# MAGIC # Set-up
# MAGIC Creates the catalog, the schemas and the volume for stream progress. Safe to run again.

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE CATALOG IF NOT EXISTS gpnip
# MAGIC COMMENT 'Global Payment Network and Intelligence Platform';

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE SCHEMA IF NOT EXISTS gpnip.bronze     COMMENT 'Raw data, exactly as it arrived';
# MAGIC CREATE SCHEMA IF NOT EXISTS gpnip.silver     COMMENT 'Checked, deduplicated and joined data';
# MAGIC CREATE SCHEMA IF NOT EXISTS gpnip.gold       COMMENT 'Facts, dimensions and business results';
# MAGIC CREATE SCHEMA IF NOT EXISTS gpnip.reference  COMMENT 'Small lookup tables, such as currencies';
# MAGIC CREATE SCHEMA IF NOT EXISTS gpnip.monitoring COMMENT 'Checks, row counts and pipeline health';
# MAGIC CREATE SCHEMA IF NOT EXISTS gpnip.ml         COMMENT 'Fraud model: answers, features and the model';

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE SCHEMA IF NOT EXISTS gpnip.realtime
# MAGIC COMMENT 'Live tables, written only by the pipeline gpnip_live';

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE VOLUME IF NOT EXISTS gpnip.bronze.checkpoints
# MAGIC COMMENT 'Stream progress for the Bronze tables. Do not edit or delete by hand';
