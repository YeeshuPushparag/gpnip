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
  type    = number
  default = 30
}

variable "running" {
  description = "false stops the server (the disk is still billed)."
  type        = bool
  default     = true
}

variable "ui_cidr" {
  description = "Optional single address (for example 203.0.113.7/32) allowed to open Jenkins on port 8080. null = no inbound at all."
  type        = string
  default     = null
}

variable "ecr_repository_arns" {
  description = "Repositories Jenkins may push to and pull from."
  type        = list(string)
}

variable "platform_role_arn" {
  description = "Terraform role Jenkins may switch to for the platform stack (MSK)."
  type        = string
}
