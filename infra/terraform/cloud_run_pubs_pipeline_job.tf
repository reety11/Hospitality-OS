locals {
  pubs_pipeline_optional_env = {
    PUBS_PIPELINE_STEPS = var.pubs_pipeline_steps
    LICENSING_SOURCES   = var.pubs_licensing_sources
  }

  pubs_pipeline_optional_env_resolved = {
    for env_name, env_value in local.pubs_pipeline_optional_env :
    env_name => trimspace(try(env_value, ""))
    if trimspace(try(env_value, "")) != ""
  }
}

resource "google_cloud_run_v2_job" "pubs_pipeline" {
  name     = "hospo-pubs-pipeline-${var.environment}"
  location = var.region

  template {
    template {
      service_account = google_service_account.ingest.email

      vpc_access {
        connector = google_vpc_access_connector.serverless.id
        egress    = "PRIVATE_RANGES_ONLY"
      }

      containers {
        image   = var.ingest_image
        command = ["python", "-m", "ingest.pubs.jobs.run_pubs_pipeline"]

        env {
          name  = "BQ_PROJECT"
          value = var.project_id
        }

        env {
          name  = "BQ_DATASET"
          value = var.pubs_bq_dataset
        }

        env {
          name  = "BQ_LOCATION"
          value = var.bigquery_location
        }

        env {
          name = "COMPANIES_HOUSE_API_KEY"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.companies_house_api_key.secret_id
              version = var.pubs_companies_house_api_key_secret_version
            }
          }
        }

        dynamic "env" {
          for_each = local.pubs_pipeline_optional_env_resolved
          content {
            name  = env.key
            value = env.value
          }
        }

        dynamic "env" {
          for_each = trimspace(try(var.pubs_llm_api_key_secret_id, "")) == "" ? [] : [trimspace(var.pubs_llm_api_key_secret_id)]
          content {
            name = "LLM_API_KEY"
            value_source {
              secret_key_ref {
                secret  = env.value
                version = var.pubs_llm_api_key_secret_version
              }
            }
          }
        }
      }
    }
  }
}
