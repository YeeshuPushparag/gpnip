# AWS infrastructure (Terraform)

```text
terraform/
  bootstrap/          one-time: the bucket that stores Terraform state
  modules/
    s3/               data lake bucket (private, encrypted, versioned, TLS-only)
    budget/           monthly cost alert (AWS Billing emails you)
    ecr/              container image repositories (immutable tags, scan on push)
    networking/       VPC, 2 public + 2 private subnets, S3 endpoint, no NAT
  main.tf  variables.tf  outputs.tf  versions.tf  backend.tf
```

One environment only (no dev/prod split): the project reuses a single set of
infrastructure, including for the final demonstration. IAM, ECR, networking,
the generator, Airflow and Jenkins servers and MSK are added later as further
modules under `modules/`.

## First time (from your machine)

Needs Terraform 1.10 or newer and AWS credentials (`aws configure`) for a user
that may create IAM roles. That user is used only for step 1.

```powershell
# 1. State bucket and the Terraform role, once (your own credentials)
cd terraform\bootstrap
terraform init
terraform apply
terraform output -raw backend_hcl | Out-File -Encoding ascii ..\backend.hcl
terraform output -raw aws_config_profile
```

Step 1 prints a `[profile gpnip]` block. Add it to your AWS config file
(`C:\Users\<you>\.aws\config`; `~/.aws/config` on Linux and macOS). It makes
the `gpnip` profile assume the `gpnip-terraform` role.

```powershell
# 2. Everything else, through the role
$env:AWS_PROFILE = "gpnip"
cd ..
terraform init -backend-config=backend.hcl
terraform plan  -var budget_email=you@example.com
terraform apply -var budget_email=you@example.com
terraform output upload_command
```

Add `--profile gpnip` to the upload command so it uses the role too. Skip the
email variable if you do not want the cost alert. `backend.hcl` and
`terraform.tfstate` files are git-ignored.

State is stored as `gpnip/foundation.tfstate`: the foundation stack, built by the
`gpnip-terraform` role from a developer machine. The later platform stack (MSK,
generator, Airflow), built by Jenkins, will get its own `gpnip/platform.tfstate`.

The bootstrap keeps its own state in `bootstrap/terraform.tfstate` on your
machine (the state bucket cannot hold the state that creates it). It describes
only the state bucket and the role, and both have protection or are cheap to
recreate.

## Roles

- `gpnip-terraform`: runs all Terraform. Trusts the user who ran the bootstrap
  and, later, the Jenkins server's role. It can touch only `gpnip-*` buckets and
  budgets today; each new module adds the permissions it needs.
- Each EC2 server (Jenkins, generator, Airflow) gets its own role when that
  server is created.

## Later: Jenkins

Jenkins runs the same commands (`init -backend-config`, `plan`, `apply`) against
the same S3 state, so laptop and Jenkins share one record of what exists. The
Jenkins server itself is created from your machine first.

## Remove everything

`terraform destroy` in `terraform/`. Empty the data bucket first (versioned
objects need `aws s3api delete-objects` or the console). The state bucket is
protected and is removed by hand if ever needed.

## Adding permissions

The `gpnip-terraform` role gets only what the modules need. When a module needs
more, the policy in `bootstrap/main.tf` grows and you re-apply the bootstrap with
your own user (`terraform apply` in `terraform/bootstrap`, without `AWS_PROFILE`
set to `gpnip`), then run the main Terraform as the role. This step added ECR
(`gpnip-*` repositories only) and networking (VPC, subnets, routes, gateway and
endpoint).
