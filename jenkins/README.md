# The platform job (Kafka)

`platform.Jenkinsfile` creates and destroys the MSK cluster in
`terraform/platform/`. It is started by hand only. The other pipeline, the
`Jenkinsfile` in the project root, tests and builds on every push.

## One-time setup in Jenkins

1. Dashboard, **New Item**, name `gpnip-platform`, type **Pipeline** (not
   Multibranch), OK.
2. **Triggers**: leave every box empty.
3. **Pipeline**, Definition: **Pipeline script from SCM**. SCM: **Git**.
   - Repository URL: `https://github.com/YeeshuPushparag/gpnip.git`, no credentials
   - Branch Specifier: `*/main`
   - Script Path: `jenkins/platform.Jenkinsfile`
4. Save, then **Build Now**. The first build reads the parameters from the file and
   runs `plan`, which changes nothing. From then on the button is called **Build
   with Parameters**.

## Use

| ACTION | What it does | Asks first |
|---|---|---|
| `plan` | Shows what would change. Changes nothing. | no |
| `apply` | Creates or updates the cluster and topics, reachable only inside the VPC. **Billed until destroyed.** | yes |
| `public` | Lets Databricks reach a cluster that already exists. `apply` turns it off again. | yes |
| `destroy` | Deletes the cluster with every event in it. | yes |

Everything except `plan` stops at **Approve**. Read the log of the Plan stage, then
approve or abort. No answer in 15 minutes aborts the build. What runs is exactly the
plan you saw.

While the cluster is public, `plan` shows 2 changes: what `apply` would do to make it
private again. That is expected.

Creating the cluster takes roughly 20 to 35 minutes. **Run `destroy` when you
finish working**: MSK cannot be stopped.

# The Airflow job (MWAA)

`airflow.Jenkinsfile` does the same for Airflow in `terraform/airflow/`: the MWAA
environment, its NAT gateway and its bucket of workflows. Set it up like the platform
job, with the name `gpnip-airflow` and the script path `jenkins/airflow.Jenkinsfile`.
The actions are `plan`, `apply` and `destroy`.

- `apply` takes roughly 25 to 45 minutes. After a change in `airflow/dags`, `apply`
  only uploads the changed files, which takes a minute.
- **Run `destroy` at the end of the day**: MWAA cannot be stopped, and it costs far more
  than Kafka. The run history is lost; workflows, settings and data are not.
- To open Airflow: AWS console, Managed Apache Airflow, `gpnip-airflow`, Open Airflow UI.
- Logs: CloudWatch, log groups `airflow-gpnip-airflow-*`. They stay after a destroy.

## If something goes wrong (both jobs)

- **AccessDenied**: the role `gpnip-terraform-platform` lacks a permission. The
  message names it; it goes in `terraform/bootstrap/platform.tf`.
- **The apply failed half way**: what was created is recorded. Run `apply` again to
  continue, or `destroy` to remove it.
- **"Error acquiring the state lock"**: an earlier run was cut off. Make sure no
  build is running, then delete `gpnip/platform.tfstate.tflock` from the state
  bucket (S3 console, your own user).
- **The build has an artifact `errored.tfstate`**: Terraform could not save its
  state to S3. Keep that file; it is the only record of what was created.
