# ADR 0019 — Generator server

Status: accepted. The server is now created by Jenkins, in a stack of its own (ADR 0028),
and is a `t3.large` (ADR 0041).

## Context

The generator image (ADR 0014) is built and pushed by Jenkins (ADR 0017, 0018).
Something has to run it near the data bucket, without keys on a laptop and
without a local Docker install.

## Decision

1. **`modules/generator-ec2`**: Amazon Linux 2023, `t3.medium`, 50 GB encrypted
   gp3 (room for generated data before upload), IMDSv2, public subnet with a public
   address and no inbound rule. Shell through Session Manager, like Jenkins.
2. **Its own role, `gpnip-generator`**, limited to: pull from the `gpnip-*` ECR
   repositories, list the data bucket, read, write and abort uploads in it (what
   `simulation.upload` does), and Session Manager. No deleting data, no pushing
   images, no other AWS service. Tests check this against the uploader.
3. **A `gpnip-generate` command** is installed at first boot. It picks the newest
   image in ECR (or `GPNIP_TAG`), logs in with a throwaway Docker config, runs
   `simulation.run` with the options given, then `simulation.upload`. The server
   never builds images; it only pulls what Jenkins pushed.
4. **Metadata hop limit 2** (Jenkins uses the default 1). The uploader runs inside
   the container and reads the server's role credentials, which needs one more
   network hop. The role is small, so this is acceptable here.
5. **No load balancer**: nothing connects to this server.
6. **The data lives in `/var/gpnip/data`** on the server until uploaded; a batch
   is never overwritten, so a second run uses `--batch N`.

## Planned

- When Airflow is built (Phase 5), the Jenkins load balancer moves out of
  `modules/jenkins-alb` into a shared module with one host rule per service
  (Jenkins, Airflow), so one load balancer serves both. `moved` blocks keep
  Terraform from recreating it, so Jenkins stays online. The certificate then
  also needs the second name.
- Airflow will trigger the same `gpnip-generate` steps instead of a person.

## Consequences

- About $35 a month if left running (`t3.medium`), plus about $4 for the disk.
  `-var generator_running=false` stops the compute charge.
- Written and wiring-tested, not applied, in the authoring environment; the first
  `terraform plan` is the first check.
