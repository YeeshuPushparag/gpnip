data "aws_caller_identity" "current" {}

locals {
  bucket_name = coalesce(var.bucket_name, "gpnip-data-${data.aws_caller_identity.current.account_id}")

  # Created by bootstrap/platform.tf, which must be applied first.
  platform_role_arn = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/gpnip-terraform-platform"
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

module "jenkins" {
  source = "./modules/jenkins-ec2"

  vpc_id              = module.networking.vpc_id
  subnet_id           = module.networking.public_subnet_ids[0]
  instance_type       = var.jenkins_instance_type
  running             = var.jenkins_running
  ui_cidr             = var.jenkins_ui_cidr
  ecr_repository_arns = values(module.ecr.repository_arns)
  platform_role_arn   = local.platform_role_arn
}

module "jenkins_alb" {
  source = "./modules/jenkins-alb"

  vpc_id                    = module.networking.vpc_id
  public_subnet_ids         = module.networking.public_subnet_ids
  instance_id               = module.jenkins.instance_id
  jenkins_security_group_id = module.jenkins.security_group_id
  zone_name                 = var.dns_zone_name
  domain                    = var.jenkins_domain
  allowed_cidrs             = var.jenkins_allowed_cidrs
}

module "generator" {
  source = "./modules/generator-ec2"

  vpc_id               = module.networking.vpc_id
  subnet_id            = module.networking.public_subnet_ids[0]
  instance_type        = var.generator_instance_type
  volume_gb            = var.generator_volume_gb
  running              = var.generator_running
  region               = var.region
  image_repository_url = module.ecr.repository_urls["gpnip-generator"]
  ecr_repository_arns  = values(module.ecr.repository_arns)
  bucket_name          = module.s3.bucket_name
  bucket_arn           = module.s3.bucket_arn
}
