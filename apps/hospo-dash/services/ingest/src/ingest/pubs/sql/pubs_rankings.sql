CREATE TABLE IF NOT EXISTS `{{dataset_id}}.pubs_rankings` (
  ranking_id STRING NOT NULL,
  premises_id STRING NOT NULL,
  target_type STRING NOT NULL,
  score_total FLOAT64,
  score_components_json JSON,
  reason_summary STRING,
  computed_at TIMESTAMP,
  source_run_id STRING,
  created_at TIMESTAMP
);
