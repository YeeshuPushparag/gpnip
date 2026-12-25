# ADR 0028 — The generator server is created by Jenkins

Status: accepted

Changes ADR 0019, where the server was part of the foundation.

## Context

The foundation is applied from a developer machine. It holds what must exist before
Jenkins can work: the network, the registry, the bucket and the Jenkins server itself.
The generator server was in it too, although nothing requires that. Kafka and Airflow
already have their own stacks and Jenkins jobs.

## Decision

1. **A stack of its own, `terraform/generator`**, with its own state file, run by the
   manual job `gpnip-generator` through `ci/platform.sh`: plan, approve, run that plan.
2. **Its role, instance profile and firewall group stay in the foundation.** The Jenkins
   role must not create permissions, and Kafka's firewall rule names that group, so the
   group has to outlive the server.
3. **The same Jenkins role** gets the least it needs: start a server only if it carries
   the tag `stack = platform` and runs with the role `gpnip-generator`; change, stop or
   delete only servers with that tag. The Jenkins server does not have it.
4. **A changed start-up script replaces the server.** The script runs only at first boot,
   and the disk holds nothing that is not in S3 after an upload.
5. **Terraform does not switch the server on or off.** Airflow and the console do.

## Consequences

- The old server is deleted and a new one is created. No data moves: batches are in S3
  and images in ECR.
- Order for a new account: bootstrap, foundation, then the Jenkins jobs.
- The foundation is still applied from a developer machine, because it holds Jenkins.
