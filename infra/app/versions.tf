terraform {
  required_version = ">= 1.10"
  required_providers {
    aws  = { source = "hashicorp/aws", version = "~> 6.0" }
    time = { source = "hashicorp/time", version = "~> 0.13" }
  }
  backend "s3" {
    key          = "inference-gateway-oss/lab/terraform.tfstate"
    encrypt      = true
    use_lockfile = true
  }
}
