resource "google_cloud_run_v2_job" "ingest" {
  name     = "hospo-ingest-${var.environment}"
  location = var.region

  template {
    template {
      service_account = google_service_account.ingest.email

      vpc_access {
        connector = google_vpc_access_connector.serverless.id
        egress    = "PRIVATE_RANGES_ONLY"
      }

      containers {
        image = var.ingest_image

        # Provide a reasonable default pattern for selecting work.
        # These are placeholders; callers (Scheduler/PubSub/manual) can override.
        args = [
          "--provider=$(PROVIDER)",
          "--start-date=$(START_DATE)",
          "--end-date=$(END_DATE)",
        ]

        env {
          name  = "DATABASE_URL"
          value = ""
        }

        env {
          name  = "PROVIDER"
          value = ""
        }

        env {
          name  = "START_DATE"
          value = ""
        }

        env {
          name  = "END_DATE"
          value = ""
        }
      }
    }
  }
}

