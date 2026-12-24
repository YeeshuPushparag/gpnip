# State in S3, apart from the foundation's. The key is written here, so this stack
# can never open the foundation's state by a wrong setting. The bucket and the role
# contain the account id and are given at init: see backend.hcl.example.
terraform {
  backend "s3" {
    key          = "gpnip/platform.tfstate"
    region       = "ap-south-1"
    encrypt      = true
    use_lockfile = true
  }
}
