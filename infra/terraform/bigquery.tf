locals {
  bigquery_raw_dataset_id     = "hospo_raw"
  bigquery_staging_dataset_id = "hospo_staging"
  bigquery_marts_dataset_id   = "hospo_marts"
}

resource "google_bigquery_dataset" "raw" {
  dataset_id = local.bigquery_raw_dataset_id
  location   = var.bigquery_location

  default_table_expiration_ms = null
}

resource "google_bigquery_dataset" "staging" {
  dataset_id = local.bigquery_staging_dataset_id
  location   = var.bigquery_location

  default_table_expiration_ms = null
}

resource "google_bigquery_dataset" "marts" {
  dataset_id = local.bigquery_marts_dataset_id
  location   = var.bigquery_location

  default_table_expiration_ms = null
}

