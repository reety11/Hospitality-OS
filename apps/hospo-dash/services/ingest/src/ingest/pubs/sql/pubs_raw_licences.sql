CREATE TABLE IF NOT EXISTS `{{dataset_id}}.pubs_raw_licences` (
  licensing_authority STRING NOT NULL,
  premises_name STRING,
  address_full STRING,
  postcode STRING,
  licence_holder_name STRING,
  licence_status STRING,
  licence_ref STRING,
  last_updated STRING,
  source_url STRING,
  row_hash STRING NOT NULL,
  raw_row_json JSON,
  ingested_at TIMESTAMP NOT NULL,
  source_run_id STRING NOT NULL
);
