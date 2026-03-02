provider "google" {
  project = var.project_id
  region  = var.region
}

# Terraform backend
# Use a partial GCS backend configuration so this repo doesn't hardcode bucket names.
# Initialize with:
#   terraform init \
#     -backend-config="bucket=<STATE_BUCKET>" \
#     -backend-config="prefix=terraform/state"
terraform {
  backend "gcs" {}
}
