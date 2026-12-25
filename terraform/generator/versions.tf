terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source = "hashicorp/aws"
      # The same version as the Kafka stack (terraform/platform). Pinned exactly, so a
      # job run next week uses the same provider as the one that was tested.
      version = "6.75.0"
    }
  }
}

provider "aws" {
  region = var.region

  # Jenkins switches to the platform role for every call (ADR 0021).
  assume_role {
    role_arn     = var.platform_role_arn
    session_name = "gpnip-generator"
  }

  # The role may start and change only servers tagged stack = platform (ADR 0028).
  default_tags {
    tags = {
      project = "gpnip"
      managed = "terraform"
      stack   = "platform"
    }
  }
}
