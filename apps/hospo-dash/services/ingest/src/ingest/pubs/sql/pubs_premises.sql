CREATE TABLE IF NOT EXISTS `{{dataset_id}}.pubs_premises` (
  premises_id STRING NOT NULL,
  name STRING,
  address_full STRING,
  postcode STRING,
  lat FLOAT64,
  lon FLOAT64,
  borough STRING,
  status STRING,
  last_seen_at TIMESTAMP,
  created_at TIMESTAMP,
  updated_at TIMESTAMP
);
