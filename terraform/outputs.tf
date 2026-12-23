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

output "ecr_repository_urls" {
  value = module.ecr.repository_urls
}

output "vpc_id" {
  value = module.networking.vpc_id
}

output "public_subnet_ids" {
  value = module.networking.public_subnet_ids
}

output "private_subnet_ids" {
  value = module.networking.private_subnet_ids
}
