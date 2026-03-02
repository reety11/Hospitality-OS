CREATE TABLE IF NOT EXISTS `{{dataset_id}}.pubs_companies` (
  company_id STRING NOT NULL,
  company_name STRING,
  company_number STRING,
  status STRING,
  registered_address STRING,
  sic_codes ARRAY<STRING>,
  company_payload JSON,
  created_at TIMESTAMP,
  updated_at TIMESTAMP
);
