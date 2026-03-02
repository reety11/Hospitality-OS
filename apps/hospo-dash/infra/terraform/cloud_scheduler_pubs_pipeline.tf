resource "google_cloud_scheduler_job" "pubs_pipeline_daily" {
  count     = var.pubs_pipeline_schedule_enabled ? 1 : 0
  name      = "hospo-${var.environment}-pubs-pipeline-daily"
  region    = var.region
  schedule  = var.pubs_pipeline_schedule
  time_zone = var.pubs_pipeline_time_zone

  http_target {
    http_method = "POST"
    uri         = "https://cloudrun.googleapis.com/v2/${google_cloud_run_v2_job.pubs_pipeline.id}:run"

    oauth_token {
      service_account_email = google_service_account.deploy.email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }

    headers = {
      "Content-Type" = "application/json"
    }

    body = base64encode(jsonencode({}))
  }
}
