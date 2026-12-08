terraform {
  required_version = ">= 1.6.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }

  # For shared team state across engineers & CI/CD, uncomment and point to a GCS bucket:
  # backend "gcs" {
  #   bucket = "your-project-tfstate"
  #   prefix = "a4i-housing/session-state"
  # }
}

provider "google" {
  project = var.project_id
  region  = var.region
}
