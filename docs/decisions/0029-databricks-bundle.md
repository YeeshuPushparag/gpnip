# ADR 0029 — The Databricks code is a bundle in this repository

Status: accepted

## Context

The notebooks, the live pipeline and the jobs existed only in the workspace. A deleted
notebook would have been lost, the jobs were made by a notebook, and the Kafka addresses
and the bucket were written into several files.

## Decision

1. **One bundle in `databricks/`** holds the notebooks, the pipeline and the jobs.
2. **Notebooks stay notebooks.** They are the steps of the jobs, and most of them are SQL.
   Logic worth testing moves to `src/lakehouse` and is imported.
3. **One target, `prod`.** There is one workspace and one catalog. A second target would
   need a second catalog, because the table names contain `gpnip`.
4. **Values are variables without defaults.** The Kafka addresses, the bucket, the
   workspace and the login come from the environment of the deployment, because this
   repository is public. Jobs hand them to the notebooks as parameters.
5. **The existing pipeline and jobs are taken over** with `bundle deployment bind`. A
   second pipeline would start with empty tables. `prevent_destroy` keeps a deployment
   from deleting the pipeline, which would delete its tables.
6. **The live job is deployed paused.** It uses compute all the time while it is on.
7. **Spark tests run in Jenkins** with a real local Spark. On a computer without Java they
   are skipped. Delta commands such as `MERGE` are not covered; the checks at the end of the
   daily job cover their results.

## Consequences

- Changes are made here and deployed; edits in the deployed folder are overwritten.
- Tests in Jenkins take longer, because Java and Spark are installed for every run.
- The job that keeps the pipeline on is now called `gpnip_live_stream`, so that it no
  longer has the same name as the pipeline.
