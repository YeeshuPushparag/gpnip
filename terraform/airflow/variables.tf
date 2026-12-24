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

variable "airflow_version" {
  type    = string
  default = "3.2.1"
}

variable "environment_class" {
  type    = string
  default = "mw1.small"
}
