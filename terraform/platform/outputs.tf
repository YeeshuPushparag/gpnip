output "cluster_name" {
  value = aws_msk_cluster.this.cluster_name
}

output "cluster_arn" {
  value = aws_msk_cluster.this.arn
}

output "bootstrap_brokers" {
  description = "Broker addresses for clients (TLS, IAM login). Private: they answer only inside the VPC."
  value       = aws_msk_cluster.this.bootstrap_brokers_sasl_iam
}

output "bootstrap_brokers_public" {
  description = "Broker addresses for Databricks (TLS, IAM login). Empty while public access is off."
  value       = aws_msk_cluster.this.bootstrap_brokers_public_sasl_iam
}

output "topics" {
  value = sort([for topic in aws_msk_topic.payment : topic.name])
}
