terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }

  # Configured at init time via -backend-config (see scripts/deploy.sh):
  #   bucket = "llm-arena-tfstate-<account_id>"
  #   key    = "foundation/terraform.tfstate"
  #   region = "us-east-1", use_lockfile = true
  backend "s3" {}
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      project = "llm-arena"
    }
  }
}
