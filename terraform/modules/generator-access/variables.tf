variable "name" {
  type    = string
  default = "gpnip"
}

variable "vpc_id" {
  type = string
}

variable "region" {
  type = string
}

variable "ecr_repository_arns" {
  description = "Repositories the server may pull from."
  type        = list(string)
}

variable "bucket_arn" {
  description = "Data bucket the uploader writes to."
  type        = string
}

variable "kafka_cluster_name" {
  description = "MSK cluster this server publishes to, created by terraform/platform."
  type        = string
  default     = "gpnip-kafka"
}
