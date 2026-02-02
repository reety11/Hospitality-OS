resource "google_cloud_run_service" "api" {
  name     = var.cloud_run_api_name
  location = var.gcp_region

  template {
    spec {
      containers {
        image = var.cloud_run_placeholder_image
      }
    }
  }

  traffic {
    percent         = 100
    latest_revision = true
  }
}

resource "google_cloud_run_service" "worker" {
  name     = var.cloud_run_worker_name
  location = var.gcp_region

  template {
    spec {
      containers {
        image = var.cloud_run_placeholder_image
      }
    }
  }

  traffic {
    percent         = 100
    latest_revision = true
  }
}
