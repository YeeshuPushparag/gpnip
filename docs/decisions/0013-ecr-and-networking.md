# ADR 0013 — Container registry, networking and state naming

Status: accepted

## Context

Phase 3 builds the AWS foundation before any server runs. ECR and networking
cost almost nothing while idle; servers and MSK do, so they come later.

## Decision

1. **ECR (`modules/ecr`)**: repository `gpnip-generator`. Tags are immutable so a
   pushed version never changes; scan on push; AES256; only the newest 10 images
   are kept.
2. **Networking (`modules/networking`)**: one VPC (10.20.0.0/16), two availability
   zones, two public and two private subnets, internet gateway, and a free S3
   gateway endpoint. Public subnets host Jenkins, generator and Airflow servers
   (public IP set per server, access limited by security groups added with each
   server). Private subnets are for MSK. **No NAT gateway**: it costs about $30 a
   month and nothing in the design needs private-subnet internet access yet.
3. **State naming**: the foundation stack's state is `gpnip/foundation.tfstate`.
   The Jenkins-owned platform stack will use `gpnip/platform.tfstate`.
4. **Permissions** of the `gpnip-terraform` role grow only by what is added:
   `gpnip-*` ECR repositories and VPC networking actions.

## Consequences

- Servers built later can attach to the existing subnets without touching the
  network.
- Servers in private subnets that need the internet would need a NAT or more
  endpoints; that is a later decision.
- Terraform was written without being run in the build environment; the first
  `terraform plan` is the first check.
