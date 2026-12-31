# Databricks notebook source
# MAGIC %md
# MAGIC # Monitoring
# MAGIC The pipeline's event log, the times of the daily job, the used compute. The alert for warnings is in resources/alert.yml.

# COMMAND ----------

from databricks.sdk import WorkspaceClient

# COMMAND ----------

w = WorkspaceClient()

# The live job knows which pipeline it runs.
live_job = next(iter(w.jobs.list(name="gpnip_live_stream", expand_tasks=True)))
pipeline_id = live_job.settings.tasks[0].pipeline_task.pipeline_id

spark.sql(f"""
    CREATE OR REPLACE VIEW gpnip.monitoring.pipeline_log
    COMMENT 'Everything the pipeline gpnip_live wrote about its own runs'
    AS SELECT * FROM event_log('{pipeline_id}')
""")

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT
# MAGIC   origin.update_id                                   AS run,
# MAGIC   min(timestamp)                                     AS started,
# MAGIC   round((unix_timestamp(max(timestamp)) - unix_timestamp(min(timestamp))) / 60, 1) AS minutes,
# MAGIC   max_by(details:update_progress.state::STRING, timestamp)
# MAGIC     FILTER (WHERE event_type = 'update_progress')    AS result
# MAGIC FROM gpnip.monitoring.pipeline_log
# MAGIC WHERE origin.update_id IS NOT NULL
# MAGIC GROUP BY origin.update_id
# MAGIC ORDER BY started DESC
# MAGIC LIMIT 15;

# COMMAND ----------

# MAGIC %sql
# MAGIC WITH results AS (
# MAGIC   SELECT explode(from_json(
# MAGIC     details:flow_progress.data_quality.expectations::STRING,
# MAGIC     'array<struct<name:string, dataset:string, passed_records:bigint, failed_records:bigint>>'
# MAGIC   )) AS rule
# MAGIC   FROM gpnip.monitoring.pipeline_log
# MAGIC   WHERE event_type = 'flow_progress'
# MAGIC )
# MAGIC SELECT rule.name AS rule, sum(rule.passed_records) AS passed, sum(rule.failed_records) AS failed
# MAGIC FROM results
# MAGIC GROUP BY rule.name
# MAGIC ORDER BY rule.name;

# COMMAND ----------

# MAGIC %sql
# MAGIC WITH runs AS (
# MAGIC   SELECT
# MAGIC     task_key, run_id,
# MAGIC     min(period_start_time) AS started,
# MAGIC     timestampdiff(SECOND, min(period_start_time), max(period_end_time)) AS seconds
# MAGIC   FROM system.lakeflow.job_task_run_timeline
# MAGIC   WHERE job_id IN (SELECT job_id FROM system.lakeflow.jobs WHERE name = 'gpnip_lakehouse')
# MAGIC   GROUP BY task_key, run_id
# MAGIC )
# MAGIC SELECT
# MAGIC   task_key,
# MAGIC   count(*)                  AS runs,
# MAGIC   min(seconds)              AS fastest,
# MAGIC   round(median(seconds))    AS normal,
# MAGIC   max(seconds)              AS slowest,
# MAGIC   max_by(seconds, started)  AS latest
# MAGIC FROM runs
# MAGIC GROUP BY task_key
# MAGIC ORDER BY latest DESC;

# COMMAND ----------

# MAGIC %sql
# MAGIC SELECT usage_date, billing_origin_product AS product, usage_unit, round(sum(usage_quantity), 2) AS used
# MAGIC FROM system.billing.usage
# MAGIC WHERE usage_date >= current_date() - INTERVAL 7 DAYS
# MAGIC GROUP BY ALL
# MAGIC ORDER BY usage_date DESC, used DESC;
