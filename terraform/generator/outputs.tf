output "instance_id" {
  value = aws_instance.generator.id
}

output "shell" {
  description = "Or in the console: EC2, Instances, gpnip-generator, Connect, Session Manager."
  value       = "aws ssm start-session --target ${aws_instance.generator.id} --region ${var.region}"
}
