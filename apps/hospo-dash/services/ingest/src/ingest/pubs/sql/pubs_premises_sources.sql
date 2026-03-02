CREATE TABLE IF NOT EXISTS `{{dataset_id}}.pubs_premises_sources` (
  premises_id STRING NOT NULL,
  source_system STRING NOT NULL,
  source_record_id STRING NOT NULL,
  source_name STRING,
  source_payload JSON,
  match_confidence FLOAT64,
  match_method STRING,
  observed_at TIMESTAMP,
  created_at TIMESTAMP
);
