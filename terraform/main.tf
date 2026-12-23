data "aws_caller_identity" "current" {}

locals {
  bucket_name = coalesce(var.bucket_name, "gpnip-data-${data.aws_caller_identity.current.account_id}")
}

module "s3" {
  source      = "./modules/s3"
  bucket_name = local.bucket_name
}

module "budget" {
  count  = var.budget_email == null ? 0 : 1
  source = "./modules/budget"

  email             = var.budget_email
  monthly_limit_usd = var.monthly_budget_usd
}

module "ecr" {
  source       = "./modules/ecr"
  repositories = ["gpnip-generator"]
}

module "networking" {
  source = "./modules/networking"
}
