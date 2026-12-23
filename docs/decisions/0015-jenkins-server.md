# ADR 0015 — Jenkins server

Status: accepted

## Context

Phase 3 needs a Jenkins server (specification sections 12 and 19). The first
servers have to be created by a person, since Jenkins cannot create itself.

## Decision

1. **`modules/jenkins-ec2`**: one Amazon Linux 2023 `t3.medium`, 30 GB encrypted
   gp3 disk, IMDSv2 only, in a public subnet. Docker, Java 21 and Jenkins are
   installed on first boot (`user_data.sh`).
2. **No SSH, no inbound port.** Access is through Session Manager (console
   terminal, or CLI). The web page is reached by port forwarding; a single
   trusted address can optionally be allowed on 8080 (`jenkins_ui_cidr`).
3. **A public address, no NAT.** Without a NAT gateway the server needs a public
   address to reach package servers and AWS APIs. With no inbound rule, it is not
   reachable from outside.
4. **Own role** `gpnip-jenkins`: Session Manager and ECR push/pull for the
   project's repositories. It cannot yet run Terraform; trusting it from the
   `gpnip-terraform` role is added in Phase 10, once the pipelines exist.
5. **Cost control**: `jenkins_running = false` stops the instance.
6. **The Terraform role grows** by servers, security groups, and IAM for
   `gpnip-*` roles and instance profiles only (only the Session Manager managed
   policy may be attached; roles may be passed only to EC2). An explicit deny
   stops the role from changing or deleting itself.

## Known limit

A role that can create `gpnip-*` roles with their own inline policies could in
principle give such a role more than it has itself. A permissions boundary on
those roles closes this and should be added before this setup is used for
anything but a showcase.

## Consequences

- The image and server scripts were written without being run in the authoring
  environment; the first `terraform plan` and the first boot are the first checks.
- Jenkins state (jobs, credentials) lives on the server disk. Destroying the
  server loses it; backups are not set up.

## Correction (Step 18)

The first version installed Java 17. Current Jenkins releases (2.580 at the time)
require Java 21 and exit immediately on start with Java 17, which showed up as a
502 from the load balancer. The server script now installs Java 21.

Because the script runs only on a server's first boot, an already-built server is
rebuilt rather than patched:

    terraform apply -replace="module.jenkins.aws_instance.jenkins" -var budget_email=...
