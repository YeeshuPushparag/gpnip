variable "name" {
  type    = string
  default = "gpnip-monthly"
}

variable "email" {
  description = "Address that receives the alerts."
  type        = string
}

variable "monthly_limit_usd" {
  description = "Monthly limit; alerts at 80% actual and 100% forecast."
  type        = number
}
