# Databricks

Everything that runs in Databricks, as a bundle (Declarative Automation Bundles).

| Path | Content |
|---|---|
| `databricks.yml` | the bundle, its variables and its target |
| `resources/jobs.yml` | the daily job, the backfill, the training of the fraud model and the job that keeps the live pipeline on |
| `resources/pipeline.yml` | the live pipeline |
| `resources/dashboards.yml`, `dashboards/` | the dashboards |
| `notebooks/` | set-up, Bronze, Silver, Gold, checks, backfill, security, monitoring, replay, fraud model |
| `pipeline/live.py` | live events from Kafka, and the history of every customer |
| `pipeline/fraud_rules.py` | live purchases, and an alarm while an attack is still going on |
| `src/lakehouse/` | functions shared by the notebooks, tested in `tests/contracts` |

## Jobs

The three schedules, of `gpnip_lakehouse`, `gpnip_train_fraud_model` and the alert `gpnip_check_warnings`, are switched with the Jenkins job `gpnip-databricks`:
`schedules-on` and `schedules-off`. A deployment leaves them as they are.

| Job | Starts | Does |
|---|---|---|
| `gpnip_lakehouse` | every night at 02:00 Indian time | new files from S3 to Bronze, Silver, Gold, a fraud score for every new payment, then the checks and a refresh of the dashboards |
| `gpnip_backfill` | by hand, with `batch` (`2` or `1-9`) | events of old batches from S3 once more, then the daily job |
| `gpnip_replay` | by hand, when broken events wait | repairs them, then the daily job |
| `gpnip_train_fraud_model` | on the 1st of every month at 03:00, or by hand | loads the labels, trains, and changes the champion only for a better model |
| `gpnip_app_rights` | with ACTION = `app-on` in Jenkins | makes the table for the analysts' decisions and gives their app its rights |
| `gpnip_live_stream` | switched on and off by the Airflow workflows `gpnip_live_start` and `gpnip_live_stop`, or in Jenkins | keeps the live pipeline on |

These notebooks belong to no job and are run by hand: `01_setup`, `bronze/03_customer_changes`,
`05_security`, `06_monitoring`, `07_delete_customer`, `09_live_view` and `10_start_again`.

## Values that are not in the code

| Value | Where it comes from |
|---|---|
| Kafka addresses | `BUNDLE_VAR_kafka_brokers`; a new cluster has new ones |
| SQL warehouse | `BUNDLE_VAR_warehouse_id`; it runs the queries of the dashboards |
| Bucket | `BUNDLE_VAR_data_bucket`; its name contains the AWS account id |
| Workspace and login | `DATABRICKS_HOST` and `DATABRICKS_TOKEN` |
| Key for the hash codes | the Databricks secret `gpnip/hash_key` |

A notebook gets the bucket from its job. To run it by hand, fill in the boxes at the top.

## Rules

- **Edit here, not in the workspace.** The next deployment overwrites the deployed files.
- **The pipeline owns its tables.** Deleting it would delete them, so the bundle refuses to
  (`prevent_destroy`). An existing pipeline must be bound before the first deployment.
- **Functions for `foreachBatch` stay in their notebook.** They run on another machine, which
  cannot import `src/`.

## Only what is new

The daily job never calculates a whole table again:

| Table | How it finds what is new |
|---|---|
| Bronze | Auto Loader remembers the files |
| `silver.events`, `silver.transactions` | a stream of the Bronze tables, `MERGE` by id |
| `silver.payments` | a stream of the new events and purchases; a changed payment is calculated from all its events |
| `gold.fact_payments` | the Change Data Feed of `silver.payments` |
| `ml.payment_features` | cards with a payment that has no clues yet, from 2 hours before it |

The checkpoints are the memory of the streams. Whoever deletes a table deletes its checkpoint
too, and those of the tables after it. The small Gold tables are calculated from the fact table.

## Live

1. The Airflow workflow `gpnip_live_start` starts the generator server, switches the live stream
   on and starts new payments every minute. All of it goes on without Airflow.
2. Without Airflow: the Jenkins job `gpnip-databricks` with `live-on`, and `sudo gpnip-live start`
   on the generator server. The button in the workspace does not work for a job that belongs to
   a bundle. A deployment leaves the stream as it is.
3. The notebook `09_live_view` (**Run all**) draws the events every few seconds. The page
   **Live** of `GPNIP Operations` shows the last two hours, as of its last refresh.
4. To end it: the workflow `gpnip_live_stop`, or `sudo gpnip-live stop` and then `live-off`.

## Broken events

A broken event never stops the job. It waits in `silver.events_quarantine`, and the live
pipeline keeps its own in `realtime.events_broken`. What to do:

1. The check "no broken event waits for a repair" warns.
2. `gpnip_replay` repairs what it can and runs the daily job again.
3. What cannot be repaired needs a good copy in a new file. `gpnip_lakehouse` loads it, and
   `gpnip_replay` then settles the broken one.

The view `monitoring.broken_events` shows the state of every broken event.

## Fraud model

The model is `gpnip.ml.fraud_model` in Unity Catalog. The alias `champion` marks the version
that the daily job uses; its limits for CHALLENGE and BLOCK are tags of that version. To go
back to an older version, move the alias. The daily job then scores all payments again.

## Dashboards

| Dashboard | Shows |
|---|---|
| `GPNIP Payments` | the business results, only from Gold |
| `GPNIP Fraud` | the model against the rules; needs rights on `gpnip.ml` too |
| `GPNIP Operations` | one page for the health of the platform, one for the latest live show |

A deployment publishes them. To change one, change its file in `dashboards/`. A dashboard that was changed in the workspace stops
the next deployment, so that nobody's work is overwritten without a word.

## The analyst's app

`gpnip-analyst` (`app/`, `resources/app.yml`, ADR 0042): watch payments live, see what the fraud model wants to stop,
investigate a payment, card or customer, and decide what is fraud.

A deployment creates the app and uploads its code, but does not start it. The Jenkins job `gpnip-databricks` does:
`app-on` runs `notebooks/11_analyst_app` (the table for the decisions, the rights of the app) and starts the app with the
deployed code; `app-off` stops it. A deployment starts a running app again, so it gets the new code; one that is off stays off. Its address is in the workspace under
**Compute**, **Apps**.

The page Live asks the SQL warehouse every 5 seconds while it is open, for 60 minutes at most.

The monthly training learns from the decisions: where an analyst said fraud or not fraud, that counts. The test of a new
model always uses the true answers, so wrong decisions cannot make a bad model look good.

## Tests

`python -m pytest` checks the bundle and the shared functions. The Spark tests need
`pip install -r requirements/spark.txt` and Java 17 or 21; without them they are skipped.
The same goes for the fraud model and `requirements/ml.txt`, and for the app and `databricks/app/requirements.txt`.
Jenkins always runs them.
