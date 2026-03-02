locals {
  raw_extracts_bucket_name  = "${var.project_id}-hospo-${var.environment}-raw"
  dbt_artifacts_bucket_name = "${var.project_id}-hospo-${var.environment}-dbt-artifacts"
}

resource "google_storage_bucket" "raw_extracts" {
  name          = local.raw_extracts_bucket_name
  location      = var.region
  storage_class = "STANDARD"

  uniform_bucket_level_access = true
  versioning {
    enabled = true
  }

  force_destroy = false
}

resource "google_storage_bucket" "dbt_artifacts" {
  name          = local.dbt_artifacts_bucket_name
  location      = var.region
  storage_class = "STANDARD"

  uniform_bucket_level_access = true

  force_destroy = false
}

