output "bucket_name" {
  description = "Use this as --bucket in python -m simulation.upload."
  value       = module.s3.bucket_name
}

output "bucket_uri" {
  value = "s3://${module.s3.bucket_name}"
}

output "upload_command" {
  value = "python -m simulation.upload --bucket ${module.s3.bucket_name} --region ${var.region} --out data"
}
