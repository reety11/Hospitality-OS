resource "google_cloud_run_v2_service" "api" {
  name     = "hospo-api-${var.environment}"
  location = var.region

  template {
    service_account = google_service_account.api.email

    vpc_access {
      connector = google_vpc_access_connector.serverless.id
      egress    = "PRIVATE_RANGES_ONLY"
    }

    scaling {
      min_instance_count = var.api_min_instances
    }

    containers {
      image = var.api_image

      env {
        name  = "DATABASE_URL"
        value = ""
      }

      env {
        name  = "DEV_JWT_SECRET"
        value = ""
      }

      env {
        name  = "PORT"
        value = "8080"
      }
    }
  }

  traffic {
    percent = 100
    type    = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
  }
}
