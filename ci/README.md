# CI pipeline

This is the pipeline that runs on every push. The manual job for Kafka
(`ci/platform.sh`) is described in `jenkins/README.md`.

`Jenkinsfile` (project root) runs these stages on the Jenkins server:

1. **Test**: `ci/run-tests.sh` runs all tests in a clean `python:3.12-slim` container.
2. **Build image**: `ci/image.sh build` builds the generator image and runs a
   200-transaction simulation inside it, and checks that the Kafka programs load. Skipped when ECR already has the tag.
3. **Push image** (branch `main` only): `ci/image.sh push` pushes it to the ECR
   repository `gpnip-generator`.
4. **Deploy to Databricks** (branch `main` only, when `databricks/` changed):
   `ci/databricks.sh deploy`. Its set-up is in `jenkins/README.md`.

The image tag is `src-` plus a short hash of the files that go into the image
(`simulation/`, `producers/`, `schemas/`, `requirements/generator.txt`, `Dockerfile`,
`.dockerignore`). Tests run on every commit, but a commit that changes none of
those files (a README, a test, the Jenkinsfile) has the same tag as before, so
nothing is built or pushed; only the tests run. `bash ci/image.sh tag` prints the tag. The commit that
first produced an image is stored in its `git.commit` label
(`docker inspect <image>`).

The only stored secret is the Databricks token (ADR 0030); there are no AWS keys. The Jenkins server's own IAM role
(`gpnip-jenkins`) has the ECR push permission, and may switch to
`gpnip-terraform-platform` for the manual jobs and to look up the
Kafka addresses (ADR 0021).

## One-time setup in Jenkins (the repo is public, so no credentials)

1. Dashboard, **New Item**, name `gpnip`, type **Multibranch Pipeline**, OK.
2. **Branch Sources**, Add source, **GitHub**.
   Repository HTTPS URL: `https://github.com/YeeshuPushparag/gpnip`. Leave credentials empty.
3. Leave the build configuration as "by Jenkinsfile". Under **Scan Multibranch
   Pipeline Triggers**, tick "Periodically if not otherwise run" and pick 1 day
   (a safety net in case a webhook is missed). Save.
4. Under **Branch Sources**, **Behaviours**, remove **Discover pull requests from
   forks**. The repository is public, so a fork's pull request could otherwise run
   its own `Jenkinsfile` on the server and use its AWS role.
5. Jenkins scans the repository and builds `main`.

## GitHub webhook (starts a build on every push)

Repository on GitHub, **Settings, Webhooks, Add webhook**:

- Payload URL: `https://gpnip-jenkins.pushparag.online/github-webhook/`
  (keep the trailing slash)
- Content type: `application/json`
- Events: **Let me select individual events**, tick **Pushes** and **Pull requests**
- Active: ticked

GitHub shows a green tick under "Recent Deliveries" when Jenkins accepted it.

## Trying the scripts by hand

On the Jenkins server (Session Manager), inside a clone of the repository:

    bash ci/run-tests.sh
    bash ci/image.sh build
