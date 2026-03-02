-- Hospo-OS v0.1 — Xero Connector Tables (BigQuery DDL)
-- Replace {{BQ_DATASET}} with tenant dataset.
-- Notes:
-- - Raw payloads live in GCS; these are index/derived tables for queryable audit and canonicalization.

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.raw_xero_runs` (
  tenant_id STRING NOT NULL,
  run_id STRING NOT NULL,
  started_at TIMESTAMP NOT NULL,
  finished_at TIMESTAMP,
  status STRING NOT NULL, -- success|partial|failed
  error_summary STRING,
  raw_gcs_prefix STRING,
  metrics JSON
)
PARTITION BY DATE(started_at)
CLUSTER BY status;

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.raw_xero_contacts_index` (
  tenant_id STRING NOT NULL,
  xero_contact_id STRING NOT NULL,
  updated_at TIMESTAMP NOT NULL,
  is_supplier BOOL,
  is_customer BOOL,
  name STRING,
  email STRING,
  phone STRING,
  raw_gcs_uri STRING NOT NULL,
  idempotency_key STRING NOT NULL
)
PARTITION BY DATE(updated_at)
CLUSTER BY xero_contact_id;

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.raw_xero_bills_index` (
  tenant_id STRING NOT NULL,
  xero_bill_id STRING NOT NULL,
  site_id STRING,
  updated_at TIMESTAMP NOT NULL,
  bill_status STRING,
  bill_date DATE,
  due_date DATE,
  contact_id STRING,
  currency STRING,
  total NUMERIC,
  amount_due NUMERIC,
  raw_gcs_uri STRING NOT NULL,
  idempotency_key STRING NOT NULL
)
PARTITION BY bill_date
CLUSTER BY xero_bill_id, contact_id;

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.raw_xero_ledger_snapshots_index` (
  tenant_id STRING NOT NULL,
  snapshot_id STRING NOT NULL,
  snapshot_type STRING NOT NULL, -- trial_balance|pnl|balance_sheet
  period_start DATE,
  period_end DATE,
  as_of TIMESTAMP NOT NULL,
  raw_gcs_uri STRING NOT NULL,
  idempotency_key STRING NOT NULL
)
PARTITION BY DATE(as_of)
CLUSTER BY snapshot_type, period_end;

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.raw_xero_vat_index` (
  tenant_id STRING NOT NULL,
  vat_period_id STRING NOT NULL,
  as_of TIMESTAMP NOT NULL,
  raw_gcs_uri STRING NOT NULL,
  idempotency_key STRING NOT NULL
)
PARTITION BY DATE(as_of)
CLUSTER BY vat_period_id;

-- Canonical tables used by Virtual Controller (minimum)

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.bank_balance_snapshots` (
  tenant_id STRING NOT NULL,
  account_id STRING NOT NULL,
  account_name STRING,
  currency STRING,
  as_of TIMESTAMP NOT NULL,
  balance_gbp NUMERIC,
  balance_native NUMERIC,
  source_system STRING NOT NULL, -- xero
  source_record_id STRING NOT NULL,
  raw_gcs_uri STRING,
  computed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY DATE(as_of)
CLUSTER BY account_id;

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.vat_periods` (
  tenant_id STRING NOT NULL,
  vat_period_id STRING NOT NULL,
  period_start DATE,
  period_end DATE,
  due_date DATE,
  filing_frequency STRING,
  scheme STRING,
  source_system STRING NOT NULL, -- xero
  source_record_id STRING NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP(),
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
CLUSTER BY vat_period_id;

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.vat_snapshots` (
  tenant_id STRING NOT NULL,
  vat_period_id STRING NOT NULL,
  snapshot_source STRING NOT NULL, -- xero_authoritative
  as_of TIMESTAMP NOT NULL,
  net_vat_position_gbp NUMERIC,
  evidence_link STRING,
  source_system STRING NOT NULL, -- xero
  source_record_id STRING NOT NULL,
  raw_gcs_uri STRING,
  computed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY DATE(as_of)
CLUSTER BY vat_period_id;

-- Optional: Xero bills canonicalization path (B tables), kept separate if not mapped into invoice tables in v0.1

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.xero_bills` (
  tenant_id STRING NOT NULL,
  xero_bill_id STRING NOT NULL,
  site_id STRING,
  updated_at TIMESTAMP NOT NULL,
  status STRING,
  bill_date DATE,
  due_date DATE,
  contact_id STRING,
  contact_name STRING,
  currency STRING,
  total NUMERIC,
  amount_due NUMERIC,
  raw_gcs_uri STRING NOT NULL,
  source_system STRING NOT NULL DEFAULT "xero",
  source_record_id STRING NOT NULL
)
PARTITION BY bill_date
CLUSTER BY xero_bill_id, contact_id;

CREATE TABLE IF NOT EXISTS `{{BQ_DATASET}}.xero_bill_lines` (
  tenant_id STRING NOT NULL,
  xero_bill_id STRING NOT NULL,
  line_id STRING NOT NULL,
  site_id STRING,
  description STRING,
  quantity NUMERIC,
  unit_amount NUMERIC,
  account_code STRING,
  tax_type STRING,
  line_amount NUMERIC,
  raw_gcs_uri STRING NOT NULL,
  source_system STRING NOT NULL DEFAULT "xero",
  source_record_id STRING NOT NULL
)
CLUSTER BY xero_bill_id;
