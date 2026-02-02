variable "gcp_project" {
  description = "GCP project id used for Hospo-OS."
  type        = string
  default     = "Hospo-OS"
}

variable "gcp_region" {
  description = "GCP region for regional services."
  type        = string
  default     = "europe-west2"
}

variable "gcs_location" {
  description = "GCS bucket location."
  type        = string
  default     = "europe-west2"
}

variable "gcs_raw_bucket_name" {
  description = "Bucket name for raw documents (must be globally unique)."
  type        = string
  default     = "hospo-raw"
}

variable "gcs_processed_bucket_name" {
  description = "Bucket name for processed documents (must be globally unique)."
  type        = string
  default     = "hospo-processed"
}

variable "gcs_archive_age_days" {
  description = "Number of days before objects are archived."
  type        = number
  default     = 30
}

variable "tenant_slugs" {
  description = "Tenant slugs used to create per-tenant BigQuery datasets."
  type        = list(string)
  default     = ["demo"]
}

variable "bigquery_location" {
  description = "BigQuery dataset location."
  type        = string
  default     = "europe-west2"
}

variable "bigquery_table_deletion_protection" {
  description = "Protect BigQuery tables from accidental deletion."
  type        = bool
  default     = true
}

variable "cloud_run_placeholder_image" {
  description = "Container image used for Cloud Run placeholder services."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "cloud_run_api_name" {
  description = "Cloud Run service name for the API placeholder."
  type        = string
  default     = "hospo-os-api"
}

variable "cloud_run_worker_name" {
  description = "Cloud Run service name for the worker placeholder."
  type        = string
  default     = "hospo-os-worker"
}
