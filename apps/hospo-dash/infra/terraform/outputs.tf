output "service_accounts" {
  description = "Service account emails for core services."
  value = {
    api    = google_service_account.api.email
    ingest = google_service_account.ingest.email
    deploy = google_service_account.deploy.email
    web    = google_service_account.web.email
  }
}

output "artifact_registry_repositories" {
  description = "Artifact Registry repository ids for container images."
  value = {
    backend = google_artifact_registry_repository.backend.repository_id
    web     = google_artifact_registry_repository.web.repository_id
  }
}

output "cloudsql" {
  description = "Cloud SQL connection details (password stored in Secret Manager)."
  value = {
    instance_name      = google_sql_database_instance.postgres.name
    connection_name    = google_sql_database_instance.postgres.connection_name
    database           = google_sql_database.app.name
    user               = google_sql_user.app.name
    password_secret_id = google_secret_manager_secret.cloudsql_app_password.secret_id
  }
}

output "vpc_connector" {
  description = "Serverless VPC Access connector details for Cloud Run to reach private resources."
  value = {
    name   = google_vpc_access_connector.serverless.name
    region = google_vpc_access_connector.serverless.region
    id     = google_vpc_access_connector.serverless.id
  }
}

output "bigquery_datasets" {
  description = "BigQuery dataset IDs created for the data platform."
  value = {
    raw     = google_bigquery_dataset.raw.dataset_id
    staging = google_bigquery_dataset.staging.dataset_id
    marts   = google_bigquery_dataset.marts.dataset_id
  }
}

output "gcs_buckets" {
  description = "GCS bucket names for raw extracts and artifacts."
  value = {
    raw_extracts  = google_storage_bucket.raw_extracts.name
    dbt_artifacts = google_storage_bucket.dbt_artifacts.name
  }
}

output "cloud_run_services" {
  description = "Cloud Run service names created by this stack."
  value = {
    api = google_cloud_run_v2_service.api.name
    web = google_cloud_run_v2_service.web.name
  }
}

output "cloud_run_jobs" {
  description = "Cloud Run job names created by this stack."
  value = {
    ingest        = google_cloud_run_v2_job.ingest.name
    pubs_pipeline = google_cloud_run_v2_job.pubs_pipeline.name
  }
}

output "cloud_scheduler_jobs" {
  description = "Cloud Scheduler job names created by this stack."
  value = {
    sales_15m           = google_cloud_scheduler_job.ingest_sales_every_15m.name
    reservations_15m    = google_cloud_scheduler_job.ingest_reservations_every_15m.name
    nightly             = google_cloud_scheduler_job.ingest_nightly_full_refresh.name
    pubs_pipeline_daily = try(google_cloud_scheduler_job.pubs_pipeline_daily[0].name, null)
  }
}

output "pubsub_topics" {
  description = "Pub/Sub topic names created for ingestion triggers/events."
  value = {
    ingest_sales        = google_pubsub_topic.ingest_sales.name
    ingest_reservations = google_pubsub_topic.ingest_reservations.name
    ingest_finance      = google_pubsub_topic.ingest_finance.name
  }
}

output "secrets" {
  description = "Secret Manager secret ids (values must be set via secret versions)."
  value = {
    dev_jwt_secret          = google_secret_manager_secret.dev_jwt_secret.secret_id
    xero_client_id          = google_secret_manager_secret.xero_client_id.secret_id
    xero_client_secret      = google_secret_manager_secret.xero_client_secret.secret_id
    xero_redirect_uri       = google_secret_manager_secret.xero_redirect_uri.secret_id
    companies_house_api_key = google_secret_manager_secret.companies_house_api_key.secret_id
  }
}
