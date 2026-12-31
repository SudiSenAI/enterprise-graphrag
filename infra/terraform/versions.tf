terraform {
  # Ephemeral values and write-only arguments (1.11) keep generated secrets out of the state file.
  required_version = ">= 1.11"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.7"
    }
  }

  # Fill in with: terraform init -backend-config=environments/backend.hcl
  backend "s3" {}
}

provider "aws" {
  region = var.region
  default_tags {
    tags = {
      Project     = "rcc-graph"
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}
