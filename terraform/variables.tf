variable "region" {
  description = "AWS region for every GPNIP resource."
  type        = string
  default     = "ap-south-1"
}

variable "bucket_name" {
  description = "Data bucket name. Names are global, so the default adds your account id: gpnip-data-<account id>."
  type        = string
  default     = null
}

variable "budget_email" {
  description = "Email for cost alerts. Leave unset to skip the budget."
  type        = string
  default     = null
}

variable "monthly_budget_usd" {
  description = "Monthly cost limit in USD (alerts at 80% actual, 100% forecast)."
  type        = number
  default     = 50
}
