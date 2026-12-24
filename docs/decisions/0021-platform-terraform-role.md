# ADR 0021 — A separate Terraform role for the platform stack

Status: accepted

Changes ADR 0015, decision 4 (Jenkins was going to use `gpnip-terraform`).

## Context

Phase 4 needs an MSK cluster, created only through a manual Jenkins job. MSK
cannot be stopped, only destroyed, so it is created and destroyed often, unlike
the foundation (network, servers, buckets). Jenkins can be reached from the
internet and until now could only push images.

## Decision

1. **A second role, `gpnip-terraform-platform`**, created in `bootstrap/`. Jenkins
   does not get `gpnip-terraform`, which can change servers, roles and DNS.
2. **Only `gpnip-jenkins` can switch to it.** Trust names the account and a
   condition on the caller's role ARN, so it works before the Jenkins role exists
   and after that role is recreated. Jenkins also needs `sts:AssumeRole`, which
   the `jenkins-ec2` module grants for this one role.
3. **The laptop role has no MSK permissions** and is explicitly denied changes to
   both Terraform roles.
4. **Its own state file**, `gpnip/platform.tfstate`. The role cannot read or write
   the foundation state, so the platform stack finds the VPC, subnets and the
   generator's security group by name.
5. **Limited by name and tag.** Kafka: clusters, configurations and topics named
   `gpnip*`. Security groups: only those created with the tag `stack = platform`,
   and it cannot add that tag to an existing group.
6. **No access to messages.** It manages topics but has neither
   `kafka-cluster:ReadData` nor `kafka-cluster:WriteData`.

## Consequences

- Everything in the platform stack must be named `gpnip*` and its provider must
  set the default tag `stack = platform`.
- The bootstrap is applied before the foundation.
- Credentials last an hour at most, the AWS limit when one role switches to another.
  Terraform renews them during a longer run.
- Any job on the Jenkins server can switch to this role, so untrusted code must
  not run there. The repository is public: the multibranch job must not build pull
  requests from forks.
- `gpnip-terraform` can still edit the Jenkins server's role, so it could reach the
  platform role indirectly. This is the limit already recorded in ADR 0015; a
  permissions boundary would close it.
- IAM policies can be checked fully only by AWS. The first create and destroy of
  the cluster is that check.
