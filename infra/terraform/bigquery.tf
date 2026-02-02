resource "google_bigquery_dataset" "tenant" {
  for_each    = toset(var.tenant_slugs)
  dataset_id  = "hospo_${each.value}"
  location    = var.bigquery_location
  description = "Hospo-OS dataset for tenant ${each.value}."
}

resource "google_bigquery_table" "virtual_controller" {
  for_each   = local.tenant_table_pairs
  dataset_id = google_bigquery_dataset.tenant[each.value.tenant].dataset_id
  table_id   = each.value.table
  schema     = file("${path.module}/schemas/${each.value.table}.json")

  deletion_protection = var.bigquery_table_deletion_protection
}
