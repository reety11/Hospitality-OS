resource "google_monitoring_uptime_check_config" "api_health" {
  display_name = "hospo-${var.environment}-api-health"

  timeout = "10s"
  period  = "60s"

  http_check {
    path    = "/health"
    port    = 443
    use_ssl = true

    accepted_response_status_codes {
      status_class = "STATUS_CLASS_2XX"
    }
  }

  monitored_resource {
    type = "uptime_url"
    labels = {
      project_id = var.project_id
      host       = replace(google_cloud_run_v2_service.api.uri, "https://", "")
    }
  }
}

resource "google_monitoring_notification_channel" "email" {
  display_name = "hospo-${var.environment}-email"
  type         = "email"

  labels = {
    email_address = var.monitoring_alert_email
  }
}

resource "google_monitoring_alert_policy" "api_uptime" {
  display_name = "hospo-${var.environment}-api-uptime"
  combiner     = "OR"

  notification_channels = [google_monitoring_notification_channel.email.name]

  conditions {
    display_name = "Uptime check failed"

    condition_threshold {
      filter   = "metric.type=\"monitoring.googleapis.com/uptime_check/check_passed\" AND resource.type=\"uptime_url\" AND metric.label.check_id=\"${google_monitoring_uptime_check_config.api_health.uptime_check_id}\""
      duration = "120s"

      aggregations {
        alignment_period   = "60s"
        per_series_aligner = "ALIGN_NEXT_OLDER"
      }

      comparison      = "COMPARISON_LT"
      threshold_value = 1
      trigger {
        count = 1
      }
    }
  }
}
