# Remote state in S3. The bucket does not exist until bootstrap/ has run, and a
# backend cannot use variables, so the settings come from backend.hcl:
#   terraform init -backend-config=backend.hcl
terraform {
  backend "s3" {}
}
