CREATE TABLE IF NOT EXISTS `{{dataset_id}}.pubs_signals` (
  signal_id STRING NOT NULL,
  premises_id STRING NOT NULL,
  signal_type STRING,
  signal_value STRING,
  signal_confidence FLOAT64,
  is_primary BOOL,
  source STRING,
  source_id STRING,
  numeric_value FLOAT64,
  signal_payload JSON,
  observed_at TIMESTAMP,
  created_at TIMESTAMP
);
