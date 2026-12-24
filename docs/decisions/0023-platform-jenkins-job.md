# ADR 0023 — A manual Jenkins job for the Kafka cluster

Status: accepted

## Context

The Kafka stack (ADR 0022) costs money for every hour it exists and is created and
destroyed often. Only Jenkins may do that (ADR 0021). It must never start from a
push.

## Decision

1. **Its own job, `gpnip-platform`**, from `jenkins/platform.Jenkinsfile`, with no
   webhook and no schedule. The build pipeline stays as it is.
2. **One parameter: `plan`, `apply` or `destroy`.** `plan` comes first, so it is the
   default and a careless click changes nothing.
3. **Plan, approve, run.** The plan is saved to a file and that file is what runs.
   The approval shows the count of changes and expires after 15 minutes. If there is
   nothing to change, the job ends without asking.
4. **Only the latest commit of `main`** is accepted. The script checks it.
5. **Terraform runs from its official Docker image**, pinned to one version. The
   container shares the server's network so that it can use the server's role; no
   keys are stored.
6. **The logic is in `ci/platform.sh`**, like the other pipeline (ADR 0017).

## Consequences

- Terraform renews its one-hour credentials while it runs, so creating a cluster
  may take longer than that.
- The provider is downloaded on every run; the workspace is deleted afterwards.
- The job keeps one of the server's executors while it waits for approval.
- Anyone who can log in to Jenkins can approve. There is one user today.
- The check for `main` protects against mistakes, not against an attacker on the
  server. ADR 0021 covers that.
