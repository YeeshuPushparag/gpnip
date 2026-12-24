# Reading Kafka from Databricks

Databricks logs in with the IAM role `gpnip-databricks`, through a Unity Catalog
service credential. There is no key or password (ADR 0026).

## One-time setup

**1. Create the credential** (Databricks notebook, Python). The role does not have to
exist yet.

```python
from databricks.sdk import WorkspaceClient
from databricks.sdk.service.catalog import AwsIamRole, CredentialPurpose

credential = WorkspaceClient().credentials.create_credential(
    name="gpnip_kafka",
    purpose=CredentialPurpose.SERVICE,
    aws_iam_role=AwsIamRole(role_arn="arn:aws:iam::<account id>:role/gpnip-databricks"),
    skip_validation=True,
)
print("external id:", credential.aws_iam_role.external_id)
print("principal:  ", credential.aws_iam_role.unity_catalog_iam_arn)
```

**2. Give the external id to Terraform**, in `terraform/terraform.tfvars` (git-ignored):

```hcl
budget_email           = "you@example.com"
databricks_external_id = "<the external id>"
```

If the printed principal differs from the default of `databricks_principal_arn` in
`terraform/variables.tf`, add that line too. Then `terraform apply` in `terraform/`.

In our workspace every credential got the same external id. If a credential is created
again, compare the printed id with `terraform.tfvars`; repeat step 2 if it changed.

## Every time a cluster is created

1. Jenkins job `gpnip-platform`: `apply`, then `public`.
2. Publish on the generator server: `sudo gpnip-publish --batch 3 --rate 200`.
3. Copy `bootstrap_brokers_public` from the end of the `public` log. Every new cluster
   has new addresses. They are also in the MSK console: cluster, View client information.

## Test

```python
events = (
    spark.read.format("kafka")
    .option("kafka.bootstrap.servers", "<bootstrap_brokers_public>")
    .option("databricks.serviceCredential", "gpnip_kafka")
    .option("subscribePattern", r"payment\..*")
    .option("startingOffsets", "earliest")
    .load()
)
display(events.groupBy("topic").count().orderBy("topic"))
```

The counts must match what `gpnip-check` shows as `found` plus `repeated`.

## If it fails

- **Timeout, or no broker available:** the network. Is the cluster public (action
  `public`), and are these the public addresses (port 9198)?
- **Access denied when using the credential:** the external id in `terraform.tfvars` is
  not the credential's, or `terraform apply` was not run after changing it.
- **Topic or group authorization failed:** the role's policy in
  `terraform/databricks.tf`.
