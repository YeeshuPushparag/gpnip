output "airflow_url" {
  description = "Or in the console: Managed Apache Airflow, gpnip-airflow, Open Airflow UI."
  value       = "https://${aws_mwaa_environment.this.webserver_url}"
}

output "workflows_bucket" {
  value = aws_s3_bucket.airflow.bucket
}
