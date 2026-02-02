output "gcs_raw_bucket_name" {
  description = "Raw documents bucket name."
  value       = google_storage_bucket.raw.name
}

output "gcs_processed_bucket_name" {
  description = "Processed documents bucket name."
  value       = google_storage_bucket.processed.name
}

output "bigquery_dataset_ids" {
  description = "Per-tenant BigQuery dataset ids."
  value       = { for slug, ds in google_bigquery_dataset.tenant : slug => ds.dataset_id }
}

output "pubsub_topic_names" {
  description = "Pub/Sub topic names for event routing."
  value       = [for topic in google_pubsub_topic.topics : topic.name]
}

output "cloud_run_services" {
  description = "Cloud Run service names for API and worker placeholders."
  value = {
    api    = google_cloud_run_service.api.name
    worker = google_cloud_run_service.worker.name
  }
}
