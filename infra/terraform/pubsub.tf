resource "google_pubsub_topic" "ingest_sales" {
  name    = "ingest-sales-${var.environment}"
  project = var.project_id
}

resource "google_pubsub_topic" "ingest_reservations" {
  name    = "ingest-reservations-${var.environment}"
  project = var.project_id
}

resource "google_pubsub_topic" "ingest_finance" {
  name    = "ingest-finance-${var.environment}"
  project = var.project_id
}
