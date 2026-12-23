# One-time step: the bucket that holds Terraform state for everything else.
# Uses local state itself (it cannot store its own state in a bucket that does
# not exist yet). Run once, then never touch it again.
terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "trusted_principal_arns" {
  description = "Who may assume the Terraform role. Default: whoever runs this bootstrap. The Jenkins instance role is added when that server is created."
  type        = list(string)
  default     = null
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      project = "gpnip"
      managed = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}

locals {
  bucket_name = "gpnip-tfstate-${data.aws_caller_identity.current.account_id}"
  trusted     = coalesce(var.trusted_principal_arns, [data.aws_caller_identity.current.arn])
}

resource "aws_s3_bucket" "state" {
  bucket = local.bucket_name

  # A lost state file means Terraform forgets what it built.
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id

  versioning_configuration {
    status = "Enabled"
  }
}

# Role that runs all later Terraform. People and Jenkins assume it and get
# temporary credentials; no long-lived keys are needed for day-to-day work.
# Each EC2 server gets its own role when that server is created.
data "aws_iam_policy_document" "terraform_trust" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "AWS"
      identifiers = local.trusted
    }
  }
}

resource "aws_iam_role" "terraform" {
  name                 = "gpnip-terraform"
  assume_role_policy   = data.aws_iam_policy_document.terraform_trust.json
  max_session_duration = 3600
}

# Least privilege for what exists today: GPNIP buckets, repositories, networking
# and the cost budget.
# Each new module (IAM, ECR, EC2, MSK) adds only the actions it needs.
data "aws_iam_policy_document" "terraform_permissions" {
  statement {
    sid       = "GpnipBuckets"
    actions   = ["s3:*"]
    resources = ["arn:aws:s3:::gpnip-*", "arn:aws:s3:::gpnip-*/*"]
  }

  statement {
    sid       = "ListBuckets"
    actions   = ["s3:ListAllMyBuckets"]
    resources = ["*"]
  }

  statement {
    sid       = "GpnipRepositories"
    actions   = ["ecr:*"]
    resources = ["arn:aws:ecr:*:${data.aws_caller_identity.current.account_id}:repository/gpnip-*"]
  }

  # Networking only (VPC, subnets, routes, gateway, endpoint). Servers and
  # security groups are added with the modules that need them.
  statement {
    sid = "Networking"
    actions = [
      "ec2:Describe*",
      "ec2:CreateTags",
      "ec2:DeleteTags",
      "ec2:*Vpc*",
      "ec2:*Subnet*",
      "ec2:*RouteTable*",
      "ec2:*Route",
      "ec2:*InternetGateway*",
    ]
    resources = ["*"]
  }

  statement {
    sid       = "Budgets"
    actions   = ["budgets:*"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "terraform" {
  name   = "gpnip-terraform-permissions"
  role   = aws_iam_role.terraform.id
  policy = data.aws_iam_policy_document.terraform_permissions.json
}

output "state_bucket" {
  value = aws_s3_bucket.state.bucket
}

output "terraform_role_arn" {
  value = aws_iam_role.terraform.arn
}

output "aws_config_profile" {
  description = "Add to ~/.aws/config (Windows: C:\\Users\\<you>\\.aws\\config)"
  value       = <<-EOT
    [profile gpnip]
    role_arn       = ${aws_iam_role.terraform.arn}
    source_profile = default
    region         = ${var.region}
  EOT
}

output "backend_hcl" {
  description = "Contents for terraform/backend.hcl"
  value       = <<-EOT
    bucket       = "${aws_s3_bucket.state.bucket}"
    key          = "gpnip/foundation.tfstate"
    region       = "${var.region}"
    encrypt      = true
    use_lockfile = true
  EOT
}
