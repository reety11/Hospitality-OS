resource "google_cloud_run_v2_service" "web" {
  name     = "hospo-web-${var.environment}"
  location = var.region

  template {
    service_account = google_service_account.web.email

    scaling {
      min_instance_count = var.web_min_instances
    }

    containers {
      image = var.web_image

      env {
        name  = "API_BASE_URL"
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

