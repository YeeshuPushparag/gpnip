variable "name" {
  description = "Prefix for resource names."
  type        = string
  default     = "gpnip"
}

variable "vpc_cidr" {
  type    = string
  default = "10.20.0.0/16"
}
