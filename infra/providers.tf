provider "aws" {
  region  = var.region
  profile = "default"

  default_tags {
    tags = {
      Project   = "cloudops-mcp"
      ManagedBy = "terraform"
    }
  }
}
