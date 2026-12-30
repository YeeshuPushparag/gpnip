# Start again with a new set of customers and payments

For the change to 1 million customers (ADR 0041). Steps 4 and 5 remove data; do them only when
the steps before them are green. The live stream has to be off.

| # | Where | What | Good when |
|---|---|---|---|
| 1 | laptop | `git push`; Jenkins tests, builds the image and deploys to Databricks (Kafka must be on) | the build is green |
| 2 | Jenkins, `gpnip-platform` | `public`: adds the topic `payment.transactions`, and the cluster stays public. For a new cluster: `apply` first, then `public`, then `gpnip-databricks` with `deploy` | 7 topics |
| 3 | Jenkins, `gpnip-generator` | `apply`: a new `t3.large` with the new commands | the server is running |
| 4 | CloudShell, as an administrator | `aws s3 rm s3://<data bucket> --recursive`. The bucket keeps the deleted versions for 30 days | `aws s3 ls s3://<data bucket>` shows nothing |
| 5 | Databricks, `10_start_again` | Run all: it lists the tables and changes nothing. Then write the sentence into the box and run all again | every line says `done` |
| 6 | generator server | the command below | 20 batches uploaded |
| 7 | Databricks | run `gpnip_lakehouse` | all tasks green |
| 8 | Databricks | run `bronze/03_customer_changes`; open the pipeline `gpnip_live` and choose **Full refresh all**; run `05_security`; in Jenkins, `gpnip-databricks` with `app-on` | all green |
| 9 | Databricks | run `gpnip_train_fraud_model`, then `gpnip_lakehouse` once more, which scores the payments with the new model | all green |
| 10 | Jenkins, `gpnip-airflow` | `apply`; then switch on `gpnip_fill_pool` and `gpnip_daily_files` in Airflow | a pool is in S3 |
| 11 | Airflow | `gpnip_live_start`, and `gpnip_live_stop` at the end | payments in `09_live_view` |

Step 6, in Session Manager:

```bash
sudo gpnip-generate --customers 1000000 --cards 1500000 --merchants 100000 \
    --transactions 100000 --batches 20 --until now --schema-check sample
```

If it stops in between, `sudo gpnip-upload` uploads what is complete. Then repeat the command with
`--batch <next number>`, the remaining `--batches`, and `--until` with the moment that the first
run printed in its line `History until`.
