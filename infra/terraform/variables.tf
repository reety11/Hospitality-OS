variable "project_id" {
  description = "GCP project id to deploy into."
  type        = string
}

variable "region" {
  description = "Default region for regional resources."
  type        = string
  default     = "europe-west2"
}

variable "environment" {
  description = "Environment name (e.g., dev, prod)."
  type        = string
  default     = "dev"
}

variable "vpc_network_self_link" {
  description = "Self-link of the VPC network used for Cloud SQL private IP."
  type        = string
  default     = null
}

variable "cloudsql_tier" {
  description = "Cloud SQL machine tier."
  type        = string
  default     = "db-f1-micro"
}

variable "vpc_connector_cidr" {
  description = "CIDR range for Serverless VPC Access connector (e.g., 10.8.0.0/28)."
  type        = string
  default     = "10.8.0.0/28"
}

variable "bigquery_location" {
  description = "BigQuery dataset location (e.g., EU, US). Defaults to EU."
  type        = string
  default     = "EU"
}

variable "api_image" {
  description = "Container image for the API Cloud Run service (Artifact Registry path)."
  type        = string
  default     = "europe-west2-docker.pkg.dev/PROJECT_ID/hospo-backend/api:latest"
}

variable "web_image" {
  description = "Container image for the Web Cloud Run service (Artifact Registry path)."
  type        = string
  default     = "europe-west2-docker.pkg.dev/PROJECT_ID/hospo-web/web:latest"
}

variable "api_min_instances" {
  description = "Minimum instances for API Cloud Run service."
  type        = number
  default     = 0
}

variable "web_min_instances" {
  description = "Minimum instances for Web Cloud Run service."
  type        = number
  default     = 0
}

variable "ingest_image" {
  description = "Container image for the ingest Cloud Run Job (Artifact Registry path)."
  type        = string
  default     = "europe-west2-docker.pkg.dev/PROJECT_ID/hospo-backend/ingest:latest"
}

variable "pubs_bq_dataset" {
  description = "BigQuery dataset ID used by the pubs pipeline job."
  type        = string
  default     = "hospo_raw"
}

variable "pubs_pipeline_steps" {
  description = "Optional comma-separated pubs pipeline steps override (e.g. osm,fhrs,licensing,canonical,signals,companies,ranking)."
  type        = string
  default     = null
  nullable    = true
}

variable "pubs_licensing_sources" {
  description = "Optional comma-separated subset of licensing sources for pubs ingest (e.g. camden,ealing)."
  type        = string
  default     = null
  nullable    = true
}

variable "pubs_pipeline_schedule_enabled" {
  description = "Whether Cloud Scheduler should trigger the pubs pipeline job."
  type        = bool
  default     = true
}

variable "pubs_pipeline_schedule" {
  description = "Cron schedule for the pubs pipeline scheduler trigger."
  type        = string
  default     = "0 3 * * *"
}

variable "pubs_pipeline_time_zone" {
  description = "Time zone for the pubs pipeline scheduler trigger."
  type        = string
  default     = "Etc/UTC"
}

variable "pubs_companies_house_api_key_secret_version" {
  description = "Secret Manager version for COMPANIES_HOUSE_API_KEY."
  type        = string
  default     = "latest"
}

variable "pubs_llm_api_key_secret_id" {
  description = "Optional existing Secret Manager secret id for an LLM API key (injected as LLM_API_KEY when set)."
  type        = string
  default     = null
  nullable    = true
}

variable "pubs_llm_api_key_secret_version" {
  description = "Secret Manager version for optional pubs LLM API key."
  type        = string
  default     = "latest"
}

variable "monitoring_alert_email" {
  description = "Email address to notify when monitoring alerts fire (placeholder OK)."
  type        = string
  default     = "alerts@example.com"
}
