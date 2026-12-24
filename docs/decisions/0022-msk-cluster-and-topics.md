# ADR 0022 — The Kafka cluster and its topics

Status: accepted (points 1 and 3 changed by ADR 0026: public subnets, optional public access)

## Context

Phase 4 needs Amazon MSK (specification section 4.3): two brokers, low cost, TLS
and authentication. It is used for a few hours at a time and cannot be stopped,
only destroyed.

## Decision

1. **A separate stack, `terraform/platform/`**, with state in
   `gpnip/platform.tfstate`, run by Jenkins through `gpnip-terraform-platform`
   (ADR 0021). It finds the network and the generator's security group by name and
   never reads the foundation's state.
2. **2 x `kafka.t3.small`, 10 GB each, Kafka 3.9 with ZooKeeper.** AWS does not
   offer `kafka.t3.small` with KRaft, and 3.9 is the last version with ZooKeeper.
3. **IAM login over TLS only**, port 9098, from the generator's security group
   only. No passwords to store and no public access.
4. **Topics are Terraform resources** (`aws_msk_topic`), created through the MSK
   API, so Jenkins needs no network path to the brokers. This needs AWS provider
   6.x; the foundation stays on 5.x.
5. **Six topics, not the seven in the specification.** No event belongs to
   `payment.transactions` yet (see `simulation/driver/domains.py`).
6. **Automatic topic creation is off**, so a mistyped topic name is an error.
7. **3 partitions, 2 copies, 7 days.** S3 keeps the full history.
8. **`min.insync.replicas = 1`.** With two brokers, 2 would stop every write while
   one broker restarts, which AWS maintenance does. The producer still asks for
   all in-sync copies (`acks=all`).

## Consequences

- While one broker is down, an event may exist in one copy only, and is lost if
  the second broker fails too. The batch can be published again from S3. With
  three brokers this would be 3 copies and `min.insync.replicas = 2`.
- Destroying the cluster deletes its events and consumer positions. Consumers must
  start again from the beginning of the new topics.
- The provider is pinned to one exact version instead of a committed lock file,
  because this stack is never initialised on a developer machine.
- Partition counts and disk size can grow but never shrink.
- A plan was checked against a mock of AWS. The mock does not create clusters, so
  the first Jenkins run is the first real test.
