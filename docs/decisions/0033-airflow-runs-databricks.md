# ADR 0033 — Airflow starts the daily Databricks job

Status: replaced by ADR 0038

## Context

The workflow brought a new batch to Kafka and stopped there. The job `gpnip_lakehouse` had
to be started by hand afterwards.

## Decision

1. The last step of `gpnip_new_batch` starts `gpnip_lakehouse` through the Databricks API,
   shows the state of its tasks and waits. If the job fails, the workflow fails.
2. It is a small file with Python's own library (`gpnip_databricks.py`) and not the
   Databricks provider, because MWAA would have to install that at every start.
3. The job is found by its exact name. Its id is not written down.
4. Every try gives Databricks a token of its own, so a repeated request never starts the
   job twice, and a step that is run again gets a new run.
5. The login (workspace address and token) is one encrypted value in Parameter Store,
   `/gpnip/airflow/databricks`. The Jenkins job `gpnip-airflow` writes it on `apply` and
   deletes it on `destroy`. Jenkins may write it and not read it; Airflow may only read it.
6. The generator server is stopped as soon as Kafka is checked. It is not needed for the
   Databricks job.

## Consequences

- The token is stored in two places, Jenkins and Parameter Store, and entered in one.
- It is a personal token and expires. After renewing it in Jenkins, `apply` hands it over.
  A company would use a service principal.
- The live pipeline is not started by Airflow. A stream has no end, so there is nothing to
  wait for.
