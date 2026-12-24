variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "name" {
  description = "Prefix the foundation stack used for its resources."
  type        = string
  default     = "gpnip"
}

variable "platform_role_arn" {
  description = "The gpnip-terraform-platform role, created by terraform/bootstrap."
  type        = string

  validation {
    condition     = endswith(var.platform_role_arn, ":role/gpnip-terraform-platform")
    error_message = "This stack runs only through the gpnip-terraform-platform role."
  }
}

variable "broker_instance_type" {
  type    = string
  default = "kafka.t3.small"
}

variable "broker_volume_gb" {
  description = "Disk per broker. It can be raised later, never lowered."
  type        = number
  default     = 10
}

variable "topic_partitions" {
  description = "Partitions per topic. It can be raised later, never lowered."
  type        = number
  default     = 3
}

variable "topic_retention_hours" {
  description = "How long events stay in Kafka. S3 keeps the full history."
  type        = number
  default     = 168
}

variable "public_access" {
  description = "Lets clients outside the VPC (Databricks) reach the brokers. Only for a cluster that already exists."
  type        = bool
  default     = false
}
