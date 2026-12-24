# ADR 0025 — Publishing from the generator server

Status: accepted

Extends ADR 0019 (the server) and ADR 0024 (the producer).

## Decision

1. **Two more commands, `gpnip-publish` and `gpnip-check`**, built like
   `gpnip-generate`: they pull the newest image (or `GPNIP_TAG`) and run it.
2. **They run through Docker Compose** (specification, section 4.2), from
   `/usr/local/lib/gpnip/compose.yml`. A continuous producer can later be one more
   service in that file. Generating and uploading stay as they were.
3. **Compose is one fixed version from its GitHub release, checked against its
   SHA-256.** Amazon Linux's Docker package does not include it. It is installed last,
   so a failed download does not affect the other commands.
4. **The server's role may use the topics, not manage them:** connect to `gpnip-kafka`,
   read and write `payment.*`, and use the one consumer group `gpnip-check`. Creating
   and deleting topics stays with the Jenkins role (ADR 0021).
5. **The cluster's random id is a wildcard in the policy**, so the permission stays
   valid when the cluster is destroyed and created again, and the foundation can be
   applied while there is no cluster.
6. **`WriteData` on `transactional-id`** is included because MSK requires it for
   idempotent writes, although the producer uses no transactions.

## Consequences

- The server has to be replaced once to get the commands. Its data is in S3.
- The security group is not replaced, so the cluster's firewall rule stays valid.
- The commands were run against a real Docker and Compose with a stand-in image. IAM
  login to MSK can be tested only on the server.
