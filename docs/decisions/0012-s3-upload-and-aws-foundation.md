# ADR 0012 — S3 upload and AWS foundation

Status: accepted

## Context

Kafka and Databricks run in the cloud, not on a developer machine. The dataset
therefore has to reach S3 first (project specification, Phase 3), in the layout
Auto Loader will read.

## Decision

1. **Terraform in `terraform/`**, one environment, split into modules
   (`modules/s3`, `modules/budget`; IAM, ECR, networking, EC2 and MSK follow).
   The S3 bucket is private, encrypted, TLS-only and versioned with 30-day
   expiry of old versions. The default name is `gpnip-data-<account id>`
   because bucket names are global. The monthly budget alert is optional
   (created only when `budget_email` is set).
   There is no dev/prod split: the project reuses one set of infrastructure,
   so a second environment would only double the cost.
   State lives in S3 (`gpnip-tfstate-<account id>`, versioned, locked with
   `use_lockfile`, Terraform 1.10+) so a laptop and Jenkins share it. That bucket
   is created once by `terraform/bootstrap/`, which uses local state.
   The first apply runs from a developer machine because Jenkins is itself
   created by this Terraform; afterwards Jenkins can run it.
2. **Roles, not keys.** The bootstrap also creates the `gpnip-terraform` role
   (trusts whoever ran it; Jenkins' instance role is added later), limited to
   `gpnip-*` buckets and budgets. Terraform and the uploader run through it with
   temporary credentials (`AWS_PROFILE=gpnip`). Every EC2 server gets its own
   role when it is created. The user's own keys are used only for the bootstrap.
3. **`python -m simulation.upload`** copies a dataset folder to the bucket in the
   same layout: `historical/<domain>/`, `labels/`, `runs/`, plus the world files
   under `historical/{customers,cards,merchants,terminals}/`.
4. **Only complete batches** are uploaded, and the run summary goes last, so its
   presence in S3 means the batch is complete there.
5. **Checksums, not timestamps.** Each file is verified against the run summary
   before upload and stored with its SHA-256 as object metadata. Same checksum:
   skipped. Different checksum or no checksum: error. Batches are immutable.
6. **Labels live outside `historical/`**, so an Auto Loader on `historical/`
   never ingests ground truth.
7. Credentials come from the standard AWS setup; none are stored in the project.
8. Tests use a fake S3 (`moto`), so they need no AWS account.

## Consequences

- Re-running after a failure is safe and cheap.
- Changing a batch means generating a new batch number (or using a prefix).
- Terraform was written without running `terraform validate` in the build
  environment; the first `terraform plan` on a real account is the first check.
- `terminals` is uploaded although the specification does not list it, since
  merchants refer to terminals.
