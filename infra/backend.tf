# State in the shared state bucket. The bucket name is passed at init time, so no account ID is stored in the repo:
# terraform init -backend-config="bucket=<state-bucket-name>"
terraform {
  backend "s3" {
    key          = "cloudops-mcp/terraform.tfstate"
    region       = "eu-west-3"
    profile      = "default"
    encrypt      = true
    use_lockfile = true
  }
}
