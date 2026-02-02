resource "google_storage_bucket" "raw" {
  name                        = var.gcs_raw_bucket_name
  location                    = var.gcs_location
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true

  versioning {
    enabled = true
  }

  lifecycle_rule {
    action {
      type          = "SetStorageClass"
      storage_class = "ARCHIVE"
    }

    condition {
      age = var.gcs_archive_age_days
    }
  }
}

resource "google_storage_bucket" "processed" {
  name                        = var.gcs_processed_bucket_name
  location                    = var.gcs_location
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true

  versioning {
    enabled = true
  }

  lifecycle_rule {
    action {
      type          = "SetStorageClass"
      storage_class = "ARCHIVE"
    }

    condition {
      age = var.gcs_archive_age_days
    }
  }
}
