# BigQuery demo seed (Toast + OpenTable fixtures)

This repo includes a simple dev seeder that loads fixture JSON into the canonical BigQuery **raw** tables.

## Prereqs
- A GCP project with BigQuery enabled
- A dataset (e.g. `raw`) in that project
- Local auth set up (e.g. `gcloud auth application-default login`)

## Seed

Set the BigQuery env vars:

```bash
export BQ_PROJECT="your-gcp-project"
export BQ_DATASET="raw"
```

Run the seed target (Toast by default):

```bash
make seed-demo-data
```

To seed OpenTable reservations:

```bash
python3 -m ingest seed --provider opentable --site-id site_001 --start-date 2026-01-03 --end-date 2026-01-03
```

## Verify rows exist

Run this query in the BigQuery console:

```sql
SELECT
  ingestion_date,
  site_id,
  COUNT(*) AS rows
FROM `your-gcp-project.raw.toast_checks`
GROUP BY 1, 2
ORDER BY 1 DESC;
```

For line items:

```sql
SELECT
  ingestion_date,
  site_id,
  COUNT(*) AS rows
FROM `your-gcp-project.raw.toast_line_items`
GROUP BY 1, 2
ORDER BY 1 DESC;
```

For OpenTable reservations:

```sql
SELECT
  ingestion_date,
  site_id,
  JSON_VALUE(payload, '$.reservation_id') AS reservation_id,
  TIMESTAMP(JSON_VALUE(payload, '$.scheduled_at')) AS scheduled_at,
  CAST(JSON_VALUE(payload, '$.party_size') AS INT64) AS party_size,
  JSON_VALUE(payload, '$.status') AS status
FROM `your-gcp-project.raw.opentable_reservations`
WHERE ingestion_date = '2026-01-03'
ORDER BY scheduled_at ASC
LIMIT 50;
```
