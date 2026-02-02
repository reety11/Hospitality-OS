-- Hospo-OS v0.1 — Shared Connector Tables (BigQuery DDL)
-- Use dataset-per-tenant. Replace {{BQ_DATASET}} with the tenant dataset name.

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.onboarding_connector_status` (
  tenant_id STRING NOT NULL,
  connector_name STRING NOT NULL,
  site_id STRING,
  external_account_id STRING,
  status STRING NOT NULL,
  last_checked_at TIMESTAMP,
  last_success_at TIMESTAMP,
  failure_reason STRING,
  secret_ref STRING,
  metadata JSON,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP(),
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY DATE(updated_at)
CLUSTER BY connector_name, site_id;

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.connector_runs` (
  tenant_id STRING NOT NULL,
  connector_name STRING NOT NULL,
  run_id STRING NOT NULL,
  run_type STRING NOT NULL, -- backfill|incremental|health_check
  started_at TIMESTAMP NOT NULL,
  finished_at TIMESTAMP,
  status STRING NOT NULL, -- success|partial|failed
  error_summary STRING,
  raw_gcs_prefix STRING,
  metrics JSON
)
PARTITION BY DATE(started_at)
CLUSTER BY connector_name, run_type;

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.connector_cursors` (
  tenant_id STRING NOT NULL,
  connector_name STRING NOT NULL,
  site_id STRING,
  entity_name STRING NOT NULL,
  cursor_type STRING NOT NULL, -- timestamp|opaque|page_token
  cursor_value STRING NOT NULL,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY DATE(updated_at)
CLUSTER BY connector_name, site_id, entity_name;
