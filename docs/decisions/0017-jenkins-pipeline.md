# ADR 0017 — First Jenkins pipeline

Status: accepted

## Context

Jenkins is running (ADR 0015, 0016) but has no pipeline. The generator image
(ADR 0014) has never been built, and ECR is empty.

## Decision

1. **`Jenkinsfile` at the project root**, a Multibranch Pipeline with three
   stages: Test, Build image, Push image. Push runs on `main` only.
2. **The work lives in `ci/*.sh`**, not in the Jenkinsfile, so each step can be
   read and run by hand. The Jenkinsfile starts them with `bash`, because commits
   made on Windows lose the executable bit.
3. **Tests run in a clean `python:3.12-slim` container.** The server has Docker,
   Git and Java only; nothing is installed on it for the project.
4. **The build proves the image works**: it runs a 200-transaction, sample-checked
   simulation inside the image before anything is pushed.
5. **Tags are the 12-character git commit.** ECR tags are immutable, so there is
   no `latest`. A commit already in ECR is skipped, so re-running a build is safe.
6. **No stored credentials.** The AWS CLI uses the server's role (`gpnip-jenkins`);
   the registry login goes through stdin into a throwaway Docker config. The repo
   is public, so Jenkins reads it without a token.
7. **Webhook** to `https://gpnip-jenkins.pushparag.online/github-webhook/`, with
   a daily scan as a safety net.

## Consequences

- Later phases extend the same Jenkinsfile (Terraform, Databricks bundles).
- Docker Hub rate limits apply to pulling `python:3.12-slim`; one pull per build
  is far below them.
- Tests cover the scripts' logic with stand-ins for docker, aws and git. They
  cannot prove the real `docker build`; the first Jenkins run is that check.
