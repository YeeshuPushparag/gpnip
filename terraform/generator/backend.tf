# State in S3, apart from the other stacks'. The bucket and the role contain the account
# id and are given at init: see backend.hcl.example.
terraform {
  backend "s3" {
    key          = "gpnip/generator.tfstate"
    region       = "ap-south-1"
    encrypt      = true
    use_lockfile = true
  }
}
