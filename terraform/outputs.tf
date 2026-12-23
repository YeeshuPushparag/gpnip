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

output "jenkins_instance_id" {
  value = module.jenkins.instance_id
}

output "jenkins_shell" {
  description = "Console: EC2 -> Instances -> select it -> Connect -> Session Manager. Or from a terminal:"
  value       = "aws ssm start-session --target ${module.jenkins.instance_id} --profile gpnip --region ${var.region}"
}

output "jenkins_web_forward" {
  description = "Then open http://localhost:8080"
  value       = "aws ssm start-session --target ${module.jenkins.instance_id} --profile gpnip --region ${var.region} --document-name AWS-StartPortForwardingSession --parameters portNumber=8080,localPortNumber=8080"
}

output "jenkins_url" {
  value = module.jenkins_alb.url
}

output "generator_instance_id" {
  value = module.generator.instance_id
}

output "generator_shell" {
  description = "Console: EC2 -> Instances -> gpnip-generator -> Connect -> Session Manager. Or from a terminal:"
  value       = "aws ssm start-session --target ${module.generator.instance_id} --profile gpnip --region ${var.region}"
}
