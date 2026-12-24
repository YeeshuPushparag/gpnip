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

variable "jenkins_instance_type" {
  type    = string
  default = "t3.medium"
}

variable "jenkins_running" {
  description = "Set to false to stop the Jenkins server and save compute cost."
  type        = bool
  default     = true
}

variable "jenkins_ui_cidr" {
  description = "Optional address allowed to open the Jenkins page directly, for example 203.0.113.7/32. Leave unset and use port forwarding instead."
  type        = string
  default     = null
}

variable "dns_zone_name" {
  description = "Existing Route53 hosted zone."
  type        = string
  default     = "pushparag.online"
}

variable "jenkins_domain" {
  description = "Jenkins address, inside the hosted zone."
  type        = string
  default     = "gpnip-jenkins.pushparag.online"
}

variable "jenkins_allowed_cidrs" {
  description = "Who may reach Jenkins through the load balancer."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "generator_instance_type" {
  type    = string
  default = "t3.medium"
}

variable "generator_volume_gb" {
  description = "Disk for generated data before it is uploaded."
  type        = number
  default     = 50
}

variable "generator_running" {
  description = "Set to false to stop the generator server and save compute cost."
  type        = bool
  default     = true
}

variable "databricks_external_id" {
  description = "External id our Databricks credentials use (the same for gpnip_kafka and gpnip_s3). 0000 lets nobody in."
  type        = string
  default     = "0000"
}

variable "databricks_principal_arn" {
  description = "Databricks' own role that uses the credential (the same for every AWS commercial account)."
  type        = string
  default     = "arn:aws:iam::414351767826:role/unity-catalog-prod-UCMasterRole-14S5ZJVKOTYTL"
}
