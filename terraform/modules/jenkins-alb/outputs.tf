output "url" {
  value = "https://${var.domain}"
}

output "alb_dns_name" {
  value = aws_lb.this.dns_name
}
