# ADR 0027 — Airflow on Amazon MWAA

Status: accepted

Replaces the plan in specification sections 6 and 18 (Airflow on EC2 during development,
MWAA only for the final demonstration).

## Context

Airflow is needed for a few hours a day during the last days of the project. A server of
our own would need Docker Compose, a database, a load balancer rule and a certificate.

## Decision

1. **MWAA `mw1.small`, one worker**, created and destroyed by a manual Jenkins job.
2. **One stack holds everything it needs and that costs money**: the environment, a NAT
   gateway, two private subnets and the bucket of workflows. One `destroy` ends all costs.
   The subnets are its own, so the foundation's private subnets stay without internet.
3. **The same Jenkins role** (`gpnip-terraform-platform`) and script (`ci/platform.sh`),
   with a state file of its own.
4. **Airflow's role is in the foundation.** Jenkins may hand it over to MWAA but not
   change it. It may run commands on the generator server, switch that server on and
   off, and read the data bucket.
5. **Airflow gives orders and does no work itself.** It runs the `gpnip-*` commands
   through Systems Manager, so nothing has to be installed in Airflow.
6. **Logs go to CloudWatch**, which is what MWAA supports.
7. **All settings are in Terraform.** Anything typed in the Airflow screen is lost when
   the environment is destroyed.

## Consequences

- Scheduled runs happen only while the environment exists. The workflow runs every night at
  02:00 Indian time and can be started by hand. A missed night is not made up for.
- Commands on the generator run as root through Systems Manager. The permission is limited
  to the server named `gpnip-generator`.
- The Airflow page is on the internet, behind an AWS login.
- A mock of AWS checked the network and the bucket. It cannot create MWAA, so the first
  Jenkins run is the first real test.
