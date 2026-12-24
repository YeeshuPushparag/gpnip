variable "name" {
  type    = string
  default = "gpnip"
}

variable "vpc_id" {
  type = string
}

variable "subnet_id" {
  description = "A public subnet."
  type        = string
}

variable "instance_type" {
  type    = string
  default = "t3.medium"
}

variable "volume_gb" {
  description = "Disk for generated data before it is uploaded."
  type        = number
  default     = 50
}

variable "running" {
  description = "false stops the server (the disk is still billed)."
  type        = bool
  default     = true
}

variable "region" {
  type = string
}

variable "image_repository_url" {
  description = "ECR repository to run, for example 123456789012.dkr.ecr.ap-south-1.amazonaws.com/gpnip-generator."
  type        = string
}

variable "ecr_repository_arns" {
  description = "Repositories the server may pull from."
  type        = list(string)
}

variable "bucket_name" {
  description = "Data bucket the uploader writes to."
  type        = string
}

variable "bucket_arn" {
  type = string
}

variable "kafka_cluster_name" {
  description = "MSK cluster this server publishes to, created by terraform/platform."
  type        = string
  default     = "gpnip-kafka"
}
