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

variable "instance_type" {
  description = "8 GB of memory: a pool for 1 million customers needs 5.7 GB."
  type        = string
  default     = "t3.large"
}

variable "volume_gb" {
  description = "Disk for generated data before it is uploaded."
  type        = number
  default     = 50
}

variable "kafka_cluster_name" {
  description = "MSK cluster this server publishes to, created by terraform/platform."
  type        = string
  default     = "gpnip-kafka"
}
