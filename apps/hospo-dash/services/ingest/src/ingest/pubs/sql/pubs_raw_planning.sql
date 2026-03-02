CREATE TABLE IF NOT EXISTS `{{dataset_id}}.pubs_raw_planning` (
  ingested_at TIMESTAMP NOT NULL,
  source_run_id STRING NOT NULL,
  source_id STRING NOT NULL,
  source_record_id STRING NOT NULL,
  source_url STRING,
  application_ref STRING,
  application_description STRING,
  application_address STRING,
  postcode STRING,
  application_status STRING,
  application_decision STRING,
  application_date STRING,
  source_payload JSON
);
