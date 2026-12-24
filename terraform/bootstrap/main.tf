# The bucket that holds Terraform state for everything else, and the two roles
# that run Terraform (platform.tf has the second one). Uses local state itself (it
# cannot store its own state in a bucket that does not exist yet). Run it with your
# own credentials: once at the start, and again when a role needs more permissions.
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
  description = "Who may assume the Terraform role. Default: whoever runs this bootstrap. Jenkins has its own role, gpnip-terraform-platform."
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

# Role that runs the foundation Terraform. People assume it and get temporary
# credentials; no long-lived keys are needed for day-to-day work.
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

# Least privilege for what exists today: GPNIP buckets, repositories, networking,
# servers, gpnip-* roles, DNS records, certificates, load balancers and the
# cost budget.
# Each new module adds only the actions it needs. MSK is not here on purpose: only
# Jenkins may create it, through gpnip-terraform-platform.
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
    sid = "Servers"
    actions = [
      "ec2:*Instances",
      "ec2:ModifyInstanceAttribute",
      "ec2:ModifyInstanceMetadataOptions",
      "ec2:*SecurityGroup*",
    ]
    resources = ["*"]
  }

  # Roles and instance profiles named gpnip-* only.
  statement {
    sid = "GpnipRoles"
    actions = [
      "iam:CreateRole",
      "iam:DeleteRole",
      "iam:GetRole",
      "iam:UpdateAssumeRolePolicy",
      "iam:PutRolePolicy",
      "iam:GetRolePolicy",
      "iam:DeleteRolePolicy",
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies",
      "iam:ListInstanceProfilesForRole",
      "iam:TagRole",
      "iam:UntagRole",
      "iam:CreateInstanceProfile",
      "iam:DeleteInstanceProfile",
      "iam:GetInstanceProfile",
      "iam:AddRoleToInstanceProfile",
      "iam:RemoveRoleFromInstanceProfile",
      "iam:TagInstanceProfile",
      "iam:UntagInstanceProfile",
    ]
    resources = [
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/gpnip-*",
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:instance-profile/gpnip-*",
    ]
  }

  # Only the Session Manager policy may be attached to those roles.
  statement {
    sid       = "AttachSessionManagerPolicyOnly"
    actions   = ["iam:AttachRolePolicy", "iam:DetachRolePolicy"]
    resources = ["arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/gpnip-*"]

    condition {
      test     = "ArnEquals"
      variable = "iam:PolicyARN"
      values   = ["arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"]
    }
  }

  statement {
    sid       = "PassRolesToServers"
    actions   = ["iam:PassRole"]
    resources = ["arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/gpnip-*"]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ec2.amazonaws.com"]
    }
  }

  # Jenkins address: read the existing DNS zone, add records in it, request a
  # certificate, and build the load balancer.
  statement {
    sid = "DnsCertificateLoadBalancer"
    actions = [
      "route53:GetHostedZone",
      "route53:ListHostedZones",
      "route53:ListHostedZonesByName",
      "route53:ListResourceRecordSets",
      "route53:ChangeResourceRecordSets",
      "route53:GetChange",
      "route53:ListTagsForResource",
      "acm:RequestCertificate",
      "acm:DescribeCertificate",
      "acm:DeleteCertificate",
      "acm:AddTagsToCertificate",
      "acm:RemoveTagsFromCertificate",
      "acm:ListTagsForCertificate",
      "elasticloadbalancing:*",
    ]
    resources = ["*"]
  }

  statement {
    sid       = "LoadBalancerServiceRole"
    actions   = ["iam:CreateServiceLinkedRole"]
    resources = ["arn:aws:iam::*:role/aws-service-role/elasticloadbalancing.amazonaws.com/*"]

    condition {
      test     = "StringEquals"
      variable = "iam:AWSServiceName"
      values   = ["elasticloadbalancing.amazonaws.com"]
    }
  }

  # The role may not change or delete itself or the platform role, whatever the
  # gpnip-* rules above say. Otherwise it could give itself MSK permissions.
  statement {
    sid    = "NotTheTerraformRoles"
    effect = "Deny"
    actions = [
      "iam:PutRolePolicy",
      "iam:DeleteRolePolicy",
      "iam:UpdateAssumeRolePolicy",
      "iam:AttachRolePolicy",
      "iam:DetachRolePolicy",
      "iam:DeleteRole",
    ]
    resources = [
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/gpnip-terraform",
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${local.platform_role_name}",
    ]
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
