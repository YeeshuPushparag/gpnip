variable "name" {
  type    = string
  default = "gpnip"
}

variable "vpc_id" {
  type = string
}

variable "public_subnet_ids" {
  description = "At least two, in different availability zones."
  type        = list(string)
}

variable "instance_id" {
  type = string
}

variable "jenkins_security_group_id" {
  type = string
}

variable "zone_name" {
  description = "Existing Route53 hosted zone, for example pushparag.online."
  type        = string
}

variable "domain" {
  description = "Address for Jenkins, inside the zone, for example gpnip-jenkins.pushparag.online."
  type        = string
}

variable "allowed_cidrs" {
  description = "Who may reach the load balancer. Open by default so GitHub can send webhooks; narrow it if you use polling instead."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}
