# Partial GCS backend configuration.
# Pass the state bucket dynamically at init time so no project ID is hardcoded in git:
#   terraform init -backend-config="bucket=${PROJECT_ID}-tfstate"
terraform {
  backend "gcs" {
    prefix = "a4i-housing/terraform/state"
  }
}
