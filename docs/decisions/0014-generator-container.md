# ADR 0014 — Generator container and per-image requirements

Status: accepted

## Context

The generator and uploader will run on an EC2 server from a Docker image pulled
from ECR (project specification, sections 4.2 and 12). `jsonschema` was listed
only in the dev requirements although the driver imports it at run time, so an
image built from the old `requirements.txt` would have failed.

## Decision

1. **Requirements per image** in `requirements/`: `generator.txt` (run time:
   Faker, jsonschema, boto3) and `dev.txt` (adds pytest and moto). The producer
   and Airflow images get their own files in their phases. `requirements.txt`
   and `requirements-dev.txt` stay as one-line includes so existing commands work.
2. **A test compares every third-party import under `simulation/` with
   `generator.txt`**, so a new dependency cannot be forgotten.
3. **`Dockerfile`**: Python 3.12 slim, dependencies installed before code (layer
   cache), non-root user, no credentials, `ENTRYPOINT ["python", "-m"]` so one
   image runs `simulation.run` or `simulation.upload`. On EC2 the uploader uses
   the instance role.
4. **`.dockerignore`** keeps data, Terraform state, tests, docs and git history
   out of the image.

## Consequences

- The image was written without being built in the authoring environment (no
  Docker daemon); the Dockerfile's contents and the requirements are tested, and
  the generator was run from a clean environment holding only
  `requirements/generator.txt`. The first `docker build` is the first full check.
- Changed by ADR 0024: the producer uses this image too, not one of its own.
- Image tags in ECR are immutable, so each build needs a new version tag.
