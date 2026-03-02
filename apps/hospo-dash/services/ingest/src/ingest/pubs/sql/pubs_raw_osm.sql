CREATE TABLE IF NOT EXISTS `{{dataset_id}}.pubs_raw_osm` (
  ingested_at TIMESTAMP NOT NULL,
  source_run_id STRING NOT NULL,
  osm_type STRING NOT NULL,
  osm_id INT64 NOT NULL,
  name STRING,
  lat FLOAT64,
  lon FLOAT64,
  address JSON,
  tags JSON,
  source_record_id STRING,
  source_payload JSON,
  source_url STRING
);
