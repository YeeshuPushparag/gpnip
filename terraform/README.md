# AWS infrastructure (Terraform)

```text
terraform/
  bootstrap/          your own credentials: state bucket and the two Terraform roles
  modules/
    s3/               data lake bucket (private, encrypted, versioned, TLS-only)
    budget/           monthly cost alert (AWS Billing emails you)
    ecr/              container image repositories (immutable tags, scan on push)
    networking/       VPC, 2 public + 2 private subnets, S3 endpoint, no NAT
    jenkins-ec2/      Jenkins server (t3.medium), Session Manager access, no SSH
    jenkins-alb/      HTTPS address for Jenkins: ALB, certificate, Route53 record
    generator-ec2/    Generator server (t3.medium): runs the ECR image, uploads to S3
  main.tf  variables.tf  outputs.tf  versions.tf  backend.tf
  platform/           Kafka (MSK) and its topics: own state, run only by Jenkins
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
`gpnip-terraform` role from a developer machine. The platform stack (MSK), built
only by Jenkins through `gpnip-terraform-platform`, has its own
`gpnip/platform.tfstate`.

The bootstrap keeps its own state in `bootstrap/terraform.tfstate` on your
machine (the state bucket cannot hold the state that creates it). It describes
only the state bucket and the two roles, which have protection or are cheap to
recreate.

## Roles

- `gpnip-terraform`: runs the foundation from your machine. Trusts the user who
  ran the bootstrap. It has no MSK permissions and cannot change either Terraform
  role; each new module adds the permissions it needs.
- `gpnip-terraform-platform`: runs the platform stack (MSK). Only the Jenkins
  server's role can switch to it. It can manage `gpnip*` Kafka clusters and
  topics and the security group it creates for them, and write its own state file.
  It cannot read or write Kafka messages (ADR 0021).
- Each EC2 server (Jenkins, generator, Airflow) gets its own role when that
  server is created.

## What Jenkins runs

Jenkins runs Terraform only for the platform stack, in a manual job, with its own
state file and role. The foundation, including the Jenkins server, stays with your
machine: a job that could change its own server could lock itself out.

## Remove everything

`terraform destroy` in `terraform/`. Empty the data bucket first (versioned
objects need `aws s3api delete-objects` or the console). The state bucket is
protected and is removed by hand if ever needed.

## Adding permissions

The `gpnip-terraform` role gets only what the modules need. When a module needs
more, the policy in `bootstrap/main.tf` grows and you re-apply the bootstrap with
your own user (`terraform apply` in `terraform/bootstrap`, without `AWS_PROFILE`
set to `gpnip`), then run the main Terraform as the role. The platform role works
the same way; its policy is in `bootstrap/platform.tf`.

## Jenkins server

Created by the main Terraform. It has no SSH key and no inbound port.

- **Shell:** AWS console, EC2, Instances, select `gpnip-jenkins`, Connect, tab
  **Session Manager**. The console user needs the permissions below.
- **First admin password:** in that shell, `sudo cat /var/lib/jenkins/secrets/initialAdminPassword`.
  The server needs a few minutes after it is created to finish installing.
- **Web page:** `terraform output jenkins_url` (default
  `https://gpnip-jenkins.pushparag.online`). The load balancer terminates HTTPS
  with a free certificate requested in this region and validated through your
  existing Route53 zone. Jenkins' own port 8080 accepts traffic from the load
  balancer only. After the first login, set **Manage Jenkins, System, Jenkins
  URL** to that address.
- **Who can reach it:** everyone by default, so GitHub can send webhooks; Jenkins
  requires login. Narrow it with `jenkins_allowed_cidrs`.
- **Cost:** about $55 a month if left running (server, 30 GB disk, public address and about $20 for the load balancer).
  `-var jenkins_running=false` and `terraform apply` stops the compute charge;
  the disk and address are still billed.

## Platform stack (Kafka)

`terraform/platform/` holds the MSK cluster `gpnip-kafka` and one topic per event
domain (ADR 0022). **Do not apply it from your machine**: only Jenkins may use the
role it needs, so it would be refused. Setting up and using the job:
`jenkins/README.md`.

- **Size:** 2 `kafka.t3.small` brokers with 10 GB each, in the public subnets.
- **Access:** TLS with IAM login, always. Port 9098 from the generator server; port
  9198 from anywhere, only after the job's action `public` (for Databricks, ADR 0026).
- **Topics:** `payment.authorizations`, `payment.clearing`, `payment.settlements`,
  `payment.refunds`, `payment.disputes`, `payment.fraud-signals`; 3 partitions, 2
  copies, 7 days.
- **Cost:** roughly $0.10 an hour, about $2.20 a day, at us-east-1 prices (check
  Mumbai's in the AWS pricing calculator). It cannot be stopped, only destroyed:
  destroy it when you finish working. The events can be published again from S3.
- **Order:** the foundation must exist first. Destroy this stack before the
  foundation, because the brokers sit in its subnets.

## Airflow stack (MWAA)

`terraform/airflow/` holds the MWAA environment `gpnip-airflow` (`mw1.small`, one
worker), two private subnets, a NAT gateway and the bucket with the workflows from
`airflow/dags/` (ADR 0027). Like Kafka it is run only by Jenkins: `jenkins/README.md`.
The role it runs with, `gpnip-airflow`, is in the foundation (`airflow-role.tf`).
Cost: about $0.60 an hour at us-east-1 prices, until destroyed.

## Databricks access

`databricks.tf` holds the role `gpnip-databricks`: it may read the `payment.*` topics
and nothing else. Databricks switches to it through a Unity Catalog service credential.
Set-up: `docs/operations/databricks-kafka.md`.

The role `gpnip-databricks-s3` may read the files under `historical/` in the data
bucket, through a storage credential. Set-up: `docs/operations/databricks-s3.md`.

Your own values go in `terraform/terraform.tfvars` (git-ignored; copy
`terraform.tfvars.example`). Terraform reads it by itself, so `-var budget_email=...` is
no longer needed. Keep the file: without `databricks_external_id` the next apply would
lock Databricks out.

## Generator server

Created by the main Terraform, like Jenkins: no SSH key, no inbound port, shell
through Session Manager (EC2, Instances, `gpnip-generator`, Connect, Session
Manager tab; the same console permissions as for Jenkins).

It pulls the image Jenkins pushed to ECR, so the first image must exist
(Jenkins has built one when `gpnip-generator` in ECR shows a `src-...` tag).

```bash
# in the Session Manager shell; the newest image in ECR is used
sudo gpnip-generate --transactions 5000 --batch 3
sudo gpnip-generate --transactions 5000 --batches 2 --batch 4   # two more
sudo GPNIP_TAG=src-abc123def456 gpnip-generate --transactions 5000 --batch 3
sudo gpnip-upload                       # upload what is already on the disk
sudo gpnip-upload --dry-run             # show what would be uploaded
sudo gpnip-publish --batch 3 --rate 200 # send a batch from S3 to Kafka
sudo gpnip-publish --batch 3 --dry-run  # show what would be sent
sudo gpnip-check --batch 3              # compare Kafka with S3
```

`gpnip-generate` does three things in order, with the server's own role (no keys):

1. `simulation.download`: if the server has no world (customers, cards,
   merchants), it takes the one in S3. If S3 has none, the next step creates it.
   This keeps every server on the same dataset.
2. `simulation.run` into `/var/gpnip/data`.
3. `simulation.upload` to the data bucket. A file already in S3 with the same
   content is skipped; one with different content is an error, never an
   overwrite. If this step fails, the data stays on the disk: fix the cause and
   run `sudo gpnip-upload`.

A batch is never overwritten, so each run needs a new `--batch N`.

`gpnip-publish` and `gpnip-check` need the MSK cluster (Jenkins job
`gpnip-platform`) and run through Docker Compose (ADR 0025).

The role may pull images, read and write that bucket, and read and write the
`payment.*` topics. It cannot create or delete topics.

The commands are written when the server first boots. Changing the script
in Terraform does not change a server that already exists; replace it (the data
bucket keeps everything that was uploaded):

```bash
terraform apply -replace="module.generator.aws_instance.generator" -var budget_email=you@example.com
```

If a Kafka command says that `compose` is not a docker command, its download failed
at first boot (`sudo tail -50 /var/log/cloud-init-output.log`); replace the server.

- **Cost:** about $35 a month for `t3.medium` if left running, plus the 50 GB disk.
  Stop it from the console when you are not using it, or set
  `-var generator_running=false` and apply.

Permissions the console user needs for the Session Manager tab (add as an
inline policy on your IAM user):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["ssm:StartSession", "ssm:TerminateSession", "ssm:ResumeSession",
                 "ssm:DescribeSessions", "ssm:GetConnectionStatus",
                 "ssm:DescribeInstanceInformation", "ec2:DescribeInstances"],
      "Resource": "*"
    }
  ]
}
```
