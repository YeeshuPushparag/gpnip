# ADR 0026 — Public access to Kafka, for Databricks

Status: accepted

Changes ADR 0022, points 1 and 3 (private subnets, no public access).

## Context

Databricks Free Edition runs in Databricks' own network and offers no private
connection to ours, so it cannot reach private brokers. On 24 December 2026 a Free
Edition notebook could open connections to a public test host on ports 9098 and 9198,
and could create a service credential.

## Decision

1. **The brokers move to the public subnets.** MSK allows public access only there.
2. **Public access is a separate action, `public`, in the platform job.** AWS refuses it
   while a cluster is being created. `apply` always means private, so running it again
   closes the cluster to the outside.
3. **Port 9198 is open to every address while access is public.** Free Edition publishes
   no fixed addresses to allow instead. IAM login over TLS is the protection; there is
   no other way to log in.
4. **Databricks gets its own role, `gpnip-databricks`**: connect, read `payment.*`, use
   consumer groups. It cannot write, or create or delete topics. Only Databricks' own role
   with the external id of our credential can switch to it. It is in the foundation,
   because it outlives every cluster.
5. **The generator keeps using the private port 9098.**

Rejected: a program that copies Kafka to S3 for Databricks to read (no real Kafka
streaming, and one more thing to run); a Databricks trial with private networking (ends,
and adds servers in our account).

## Consequences

- For a production system the brokers would stay private, with private networking to a
  paid Databricks workspace.
- The external id is in `terraform.tfvars` on the laptop, not in Git. Without it an apply
  falls back to `0000`, which locks Databricks out until the value is restored.
- `kafka.t3.small` accepts few new IAM connections per second, so streams should not be
  started all at once.
- Whether Free Edition can really read from the cluster is proven only by doing it.
