# AWS infrastructure (Terraform)

```text
terraform/
  bootstrap/          one-time: the bucket that stores Terraform state
  modules/
    s3/               data lake bucket (private, encrypted, versioned, TLS-only)
    budget/           monthly cost alert (AWS Billing emails you)
  main.tf  variables.tf  outputs.tf  versions.tf  backend.tf
```

One environment only (no dev/prod split): the project reuses a single set of
infrastructure, including for the final demonstration. IAM, ECR, networking,
the generator, Airflow and Jenkins servers and MSK are added later as further
modules under `modules/`.

## First time (from your machine)

Needs Terraform 1.10 or newer and AWS credentials (`aws configure`).

```bash
# 1. State bucket, once
cd terraform/bootstrap
terraform init
terraform apply
terraform output -raw backend_hcl > ../backend.hcl

# 2. Everything else
cd ..
terraform init -backend-config=backend.hcl
terraform plan                                    # nothing is created yet
terraform apply                                   # add -var budget_email=you@example.com for the cost alert
terraform output upload_command
```

`backend.hcl` and `terraform.tfstate` files are git-ignored. The bootstrap step
keeps its state in `bootstrap/terraform.tfstate` on your machine; that file only
describes the state bucket, which has `prevent_destroy` set.

## Later: Jenkins

Jenkins runs the same commands (`init -backend-config`, `plan`, `apply`) against
the same S3 state, so laptop and Jenkins share one record of what exists. The
Jenkins server itself is created from your machine first.

## Remove everything

`terraform destroy` in `terraform/`. Empty the data bucket first (versioned
objects need `aws s3api delete-objects` or the console). The state bucket is
protected and is removed by hand if ever needed.
