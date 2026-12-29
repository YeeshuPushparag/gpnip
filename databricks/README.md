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
| `src/lakehouse/` | functions shared by the notebooks, tested in `tests/contracts` |

## Jobs

| Job | Starts | Does |
|---|---|---|
| `gpnip_lakehouse` | by hand | files and Kafka to Bronze, Silver, Gold, a fraud score for every new payment, then the checks |
| `gpnip_backfill` | by hand, with `batch` (`2` or `1-9`) | events from S3 to Bronze, then the daily job |
| `gpnip_replay` | by hand, when broken events wait | repairs them, then the daily job |
| `gpnip_train_fraud_model` | by hand, when a new model is wanted; its monthly schedule is paused | loads the labels, trains, and changes the champion only for a better model |
| `gpnip_live_stream` | paused; resume it while live data is sent | keeps the live pipeline on |

These notebooks belong to no job and are run by hand: `01_setup`, `bronze/03_customer_changes`,
`05_security`, `06_monitoring` and `07_delete_customer`.

## Values that are not in the code

| Value | Where it comes from |
|---|---|
| Kafka addresses | `BUNDLE_VAR_kafka_brokers`; a new cluster has new ones |
| SQL warehouse | `BUNDLE_VAR_warehouse_id`; it runs the queries of the dashboards |
| Bucket | `BUNDLE_VAR_data_bucket`; its name contains the AWS account id |
| Workspace and login | `DATABRICKS_HOST` and `DATABRICKS_TOKEN` |
| Key for the hash codes | the Databricks secret `gpnip/hash_key` |

A notebook gets the first two from its job. To run it by hand, fill in the boxes at the top.

## Rules

- **Edit here, not in the workspace.** The next deployment overwrites the deployed files.
- **The pipeline owns its tables.** Deleting it would delete them, so the bundle refuses to
  (`prevent_destroy`). An existing pipeline must be bound before the first deployment.
- **Functions for `foreachBatch` stay in their notebook.** They run on another machine, which
  cannot import `src/`.

## Broken events

A broken event never stops the job. It waits in `silver.events_quarantine`, and the live
pipeline keeps its own in `realtime.events_broken`. To try it out:

1. `sudo gpnip-publish --batch N --damage 8` on the generator server breaks 8 settlements.
2. `gpnip_lakehouse`: the check "no broken event waits for a repair" warns.
3. `gpnip_replay` repairs what it can and runs the daily job again.
4. `sudo gpnip-publish --batch N` sends the batch once more for the rest. `gpnip_lakehouse`
   loads the good events, and `gpnip_replay` then settles the broken ones.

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

## Tests

`python -m pytest` checks the bundle and the shared functions. The Spark tests need
`pip install -r requirements/spark.txt` and Java 17 or 21; without them they are skipped.
The same goes for the fraud model and `requirements/ml.txt`.
Jenkins always runs them.
