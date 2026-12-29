# Reading the data bucket from Databricks

Databricks reads `s3://gpnip-data-<account id>/historical/` with the IAM role
`gpnip-databricks-s3`. It cannot write. The role may also read `labels/`, which has an
external location of its own, `gpnip_labels`, used only to train the fraud model.

1. **Storage credential** (Python): like the one in `databricks-kafka.md`, with
   `name="gpnip_s3"`, `purpose=CredentialPurpose.STORAGE`, the role
   `gpnip-databricks-s3` and `read_only=True`.
2. **AWS role:** `terraform apply` in `terraform/`, with the printed external id in
   `terraform.tfvars`.
3. **External location** (SQL):

```sql
CREATE EXTERNAL LOCATION gpnip_historical
URL 's3://gpnip-data-<account id>/historical'
WITH (STORAGE CREDENTIAL gpnip_s3);
```

4. **Test** (SQL): `LIST 's3://gpnip-data-<account id>/historical/';`
