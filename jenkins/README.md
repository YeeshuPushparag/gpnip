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
- `apply` also gives Airflow its login for Databricks, from the credentials
  `gpnip-databricks-host` and `gpnip-databricks-token`. With a new token, run `apply` again.
  `destroy` deletes the login.
- `gpnip_fill_pool` runs every hour and makes the next pool of payments if fewer than two are
  waiting. `gpnip_daily_files` runs at 01:00 Indian time and delivers the settlements, refunds
  and disputes of the day before. Both start and stop the generator server themselves.
- The workflows `gpnip_live_start` and `gpnip_live_stop` run only by hand. They switch the live
  payments and the live stream on and off; both go on when Airflow is destroyed.
- To open Airflow: AWS console, Managed Apache Airflow, `gpnip-airflow`, Open Airflow UI.
- Logs: CloudWatch, log groups `airflow-gpnip-airflow-*`. They stay after a destroy.

# The generator job

`generator.Jenkinsfile` does the same for the generator server in `terraform/generator/`.
Set it up like the platform job, with the name `gpnip-generator` and the script path
`jenkins/generator.Jenkinsfile`. The actions are `plan`, `apply` and `destroy`.

- `apply` takes a minute or two. The server then needs a few more minutes to install
  Docker and the `gpnip-*` commands.
- When its start-up script changed, `apply` replaces the server. The plan shows
  `must be replaced`.
- `destroy` deletes the server and its disk. Batches in S3 and images in ECR stay.
- To save money for an evening, stopping the server in the EC2 console is enough.

# The Databricks job

`databricks.Jenkinsfile` deploys the bundle in `databricks/` by hand. The `Jenkinsfile` in
the project root does the same by itself after a push to `main` that changes something in
`databricks/`. Both use `ci/databricks.sh`. With `live-on` and `live-off` the manual job
switches the live stream; a deployment leaves it as it is.

## One-time setup

1. **First close the door for strangers.** Job `gpnip`, **Configure**, Branch Sources:
   remove **Discover pull requests from forks**, Save. The repository is public, and a pull
   request can bring its own `Jenkinsfile`, which could read the token below.
2. In Databricks: your name at the top, **Settings**, **Developer**, **Manage** next to
   **Access tokens**, **Generate new token**. Name `jenkins`, lifetime 30 days; if it asks
   for a scope, all APIs. Copy the token; it is shown once.
3. In Jenkins: **Manage Jenkins**, **Credentials**, **System**, **Global credentials**,
   **Add Credentials**, kind **Secret text**, twice:

   | ID | Secret |
   |---|---|
   | `gpnip-databricks-token` | the token |
   | `gpnip-databricks-host` | the address of the workspace: `https://` up to `.com`, nothing after it |

4. Set the job up like the platform job, with the name `gpnip-databricks` and the script
   path `jenkins/databricks.Jenkinsfile`. **Build Now** runs `plan`.
5. Run it with ACTION = `bind`, once. Then `deploy`.

## Use

| ACTION | What it does | Asks first |
|---|---|---|
| `plan` | Shows what would change. Changes nothing. | no |
| `bind` | Once: the bundle takes over the pipeline and jobs that exist already. Their settings and data stay as they are until `deploy`. | no |
| `deploy` | Uploads the code and updates the jobs and the pipeline. Starts nothing. | yes |
| `live-on`, `live-off` | Switch the live stream. Airflow does the same with its live workflows. | no |
| `schedules-on`, `schedules-off` | The nightly job, the monthly training and the alert run by themselves, or not at all. A deployment keeps the choice. | no |
| `app-on` | Gives the analyst's app its rights and starts it with the deployed code. After a change of the app a push is enough while it runs: the deployment starts it again. | no |
| `app-off` | Stops the app. The Free Edition stops it by itself after 24 hours. | no |

- A plan that would create a second live pipeline or delete anything is refused.
- The Kafka addresses and the bucket are looked up in AWS. Kafka must be public.
- When the token has expired, make a new one and replace the credential.

## If something goes wrong (the Terraform jobs)

- **AccessDenied**: the role `gpnip-terraform-platform` lacks a permission. The
  message names it; it goes in `terraform/bootstrap/platform.tf`.
- **The apply failed half way**: what was created is recorded. Run `apply` again to
  continue, or `destroy` to remove it.
- **"Error acquiring the state lock"**: an earlier run was cut off. Make sure no
  build is running, then delete that stack's lock file from the state bucket (S3
  console, your own user): `gpnip/platform.tfstate.tflock`, `gpnip/airflow.tfstate.tflock`
  or `gpnip/generator.tfstate.tflock`.
- **The build has an artifact `errored.tfstate`**: Terraform could not save its
  state to S3. Keep that file; it is the only record of what was created.
