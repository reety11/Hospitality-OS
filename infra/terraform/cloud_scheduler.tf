resource "google_cloud_scheduler_job" "ingest_sales_every_15m" {
  name      = "hospo-${var.environment}-ingest-sales-15m"
  region    = var.region
  schedule  = "*/15 * * * *"
  time_zone = "Etc/UTC"

  http_target {
    http_method = "POST"
    uri         = "https://cloudrun.googleapis.com/v2/${google_cloud_run_v2_job.ingest.id}:run"

    oauth_token {
      service_account_email = google_service_account.deploy.email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }

    headers = {
      "Content-Type" = "application/json"
    }

    body = base64encode(jsonencode({
      overrides = {
        containerOverrides = [
          {
            env = [
              { name = "PROVIDER", value = "sales" },
            ]
          }
        ]
      }
    }))
  }
}

resource "google_cloud_scheduler_job" "ingest_reservations_every_15m" {
  name      = "hospo-${var.environment}-ingest-reservations-15m"
  region    = var.region
  schedule  = "*/15 * * * *"
  time_zone = "Etc/UTC"

  http_target {
    http_method = "POST"
    uri         = "https://cloudrun.googleapis.com/v2/${google_cloud_run_v2_job.ingest.id}:run"

    oauth_token {
      service_account_email = google_service_account.deploy.email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }

    headers = {
      "Content-Type" = "application/json"
    }

    body = base64encode(jsonencode({
      overrides = {
        containerOverrides = [
          {
            env = [
              { name = "PROVIDER", value = "reservations" },
            ]
          }
        ]
      }
    }))
  }
}

resource "google_cloud_scheduler_job" "ingest_nightly_full_refresh" {
  name      = "hospo-${var.environment}-ingest-nightly"
  region    = var.region
  schedule  = "0 2 * * *"
  time_zone = "Etc/UTC"

  http_target {
    http_method = "POST"
    uri         = "https://cloudrun.googleapis.com/v2/${google_cloud_run_v2_job.ingest.id}:run"

    oauth_token {
      service_account_email = google_service_account.deploy.email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }

    headers = {
      "Content-Type" = "application/json"
    }

    body = base64encode(jsonencode({
      overrides = {
        containerOverrides = [
          {
            env = [
              { name = "PROVIDER", value = "finance" },
            ]
          }
        ]
      }
    }))
  }
}

