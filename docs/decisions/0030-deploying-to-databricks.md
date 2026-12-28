# ADR 0030 — Jenkins deploys the Databricks bundle

Status: accepted

## Context

The Databricks code is a bundle in this repository (ADR 0029). The workspace already has
the live pipeline with its tables and three jobs. The repository is public.

## Decision

1. **After the tests, a push to `main` that changes `databricks/` is deployed** by the
   `Jenkinsfile` in the project root. A manual job, `gpnip-databricks`, can show, take over
   and deploy.
2. **The existing pipeline and jobs are taken over once** with `bundle deployment bind`.
   Before every deployment the plan is read by a program: creating a pipeline or deleting
   anything stops it. The tables belong to the pipeline, so a wrong plan would cost data.
   Changing the pipeline's default catalog or schema stops it too: its event log is there.
3. **What was shown is what runs.** The saved plan is deployed.
4. **Values are looked up, not stored.** The bucket follows from the AWS account. The Kafka
   addresses come from the cluster, read with the role `gpnip-terraform-platform`, which
   may see it already.
5. **The Databricks CLI has a fixed version** and is checked against the published
   checksum. It is downloaded, because its container image is no longer published.
6. **Login with a personal token** kept as a Jenkins credential. A company would use a
   service principal with only the rights it needs. Here the user owns every table, and a
   second identity would need rights on all of them.
7. **Pull requests from forks are not built**, because their `Jenkinsfile` could read the
   token.
8. **A deployment starts nothing.** Running the jobs uses the daily quota of the workspace.

## Consequences

- Jobs and pipeline are locked for changes in the workspace; changes are made here.
- A deployment pauses the live job, because its file says so.
- The token expires and has to be replaced.
