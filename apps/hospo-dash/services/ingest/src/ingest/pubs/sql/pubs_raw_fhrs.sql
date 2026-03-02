CREATE TABLE IF NOT EXISTS `{{dataset_id}}.pubs_raw_fhrs` (
  ingested_at TIMESTAMP NOT NULL,
  source_record_id STRING,
  source_payload JSON,
  source_url STRING
);
