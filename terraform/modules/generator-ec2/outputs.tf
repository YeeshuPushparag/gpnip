output "instance_id" {
  value = aws_instance.generator.id
}

output "role_arn" {
  value = aws_iam_role.generator.arn
}
