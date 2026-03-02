-- Hospo-OS v0.1 — Toast Connector Tables (BigQuery DDL)
-- Replace {{BQ_DATASET}} with tenant dataset.

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.raw_toast_runs` (
  tenant_id STRING NOT NULL,
  run_id STRING NOT NULL,
  started_at TIMESTAMP NOT NULL,
  finished_at TIMESTAMP,
  status STRING NOT NULL,
  error_summary STRING,
  raw_gcs_prefix STRING,
  metrics JSON
)
PARTITION BY DATE(started_at)
CLUSTER BY status;

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.raw_toast_checks_index` (
  tenant_id STRING NOT NULL,
  site_id STRING NOT NULL,
  toast_check_id STRING NOT NULL,
  updated_at TIMESTAMP NOT NULL,
  opened_at TIMESTAMP,
  closed_at TIMESTAMP,
  business_date DATE,
  guest_count INT64,
  net_sales NUMERIC,
  gross_sales NUMERIC,
  tips NUMERIC,
  refunds NUMERIC,
  raw_gcs_uri STRING NOT NULL,
  idempotency_key STRING NOT NULL
)
PARTITION BY COALESCE(business_date, DATE(closed_at))
CLUSTER BY site_id, toast_check_id;

-- Canonical aggregate tables

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.sales_daily` (
  tenant_id STRING NOT NULL,
  site_id STRING NOT NULL,
  service_date DATE NOT NULL,
  net_sales_gbp NUMERIC,
  gross_sales_gbp NUMERIC,
  refunds_gbp NUMERIC,
  tips_gbp NUMERIC,
  as_of TIMESTAMP NOT NULL,
  source_system STRING NOT NULL, -- toast
  source_record_id STRING NOT NULL,
  raw_gcs_uri STRING,
  computed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY service_date
CLUSTER BY site_id;

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.covers_daily` (
  tenant_id STRING NOT NULL,
  site_id STRING NOT NULL,
  service_date DATE NOT NULL,
  covers INT64,
  covers_source_note STRING, -- guest_count_sum|unavailable
  as_of TIMESTAMP NOT NULL,
  source_system STRING NOT NULL, -- toast
  source_record_id STRING NOT NULL,
  raw_gcs_uri STRING,
  computed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY service_date
CLUSTER BY site_id;

-- Derived by daypart using site_config.service_windows

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.sales_by_daypart` (
  tenant_id STRING NOT NULL,
  site_id STRING NOT NULL,
  service_date DATE NOT NULL,
  daypart STRING NOT NULL, -- lunch|dinner|other
  net_sales_gbp NUMERIC,
  covers INT64,
  as_of TIMESTAMP NOT NULL,
  source_system STRING NOT NULL, -- toast
  source_record_id STRING NOT NULL,
  raw_gcs_uri STRING,
  computed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY service_date
CLUSTER BY site_id, daypart;

-- Optional: labour hours daily (if Toast provides timeclock)

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.labour_hours_daily` (
  tenant_id STRING NOT NULL,
  site_id STRING NOT NULL,
  service_date DATE NOT NULL,
  total_hours NUMERIC,
  as_of TIMESTAMP NOT NULL,
  source_system STRING NOT NULL, -- toast
  source_record_id STRING NOT NULL,
  raw_gcs_uri STRING,
  computed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY service_date
CLUSTER BY site_id;
