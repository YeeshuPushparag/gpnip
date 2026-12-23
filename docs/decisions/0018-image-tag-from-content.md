# ADR 0018 — Image tag from the image's contents

Status: accepted (replaces the commit-based tag in ADR 0017, point 5)

## Context

ADR 0017 tagged each image with the git commit, so every commit to `main`
pushed a new image, including README or test changes. ECR keeps only the newest
10 images, so a run of unrelated commits could expire images still in use.

## Decision

1. **Tag = `src-` + 12 characters of a hash of the image's inputs**: the
   Dockerfile, `.dockerignore`, `requirements/generator.txt`, `simulation/` and
   `schemas/`, taken from git so file contents count, not timestamps.
2. **Tests still run on every commit.** Only the push depends on the tag.
3. **The push is skipped when ECR already has the tag**, so unrelated commits push
   nothing, and a failed push is retried by the next build (no dependence on
   Jenkins' "changed files" detection).
4. **The commit is recorded as an image label** (`git.commit`), the commit that
   first produced that content.

## Consequences

- A tag now names the code, not a commit; two commits with identical image
  inputs share one image.
- **The build is skipped too when ECR already has the tag.** Only tests run for
  commits that do not change the image. A commit that changes the Dockerfile or
  code has a new tag, so it is built, smoke-tested and pushed. If ECR cannot be
  asked, the build runs anyway.
- A base-image security update does not change the tag. Picking those up needs a
  scheduled rebuild, which is left for later.
- The one image already in ECR (tagged with a commit) stays until it expires.
