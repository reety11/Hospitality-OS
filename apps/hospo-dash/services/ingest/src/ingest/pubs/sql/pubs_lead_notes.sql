CREATE TABLE IF NOT EXISTS `{{dataset_id}}.pubs_lead_notes` (
  premises_id STRING NOT NULL,
  stage STRING,
  notes STRING,
  tenure STRING,
  title_number STRING,
  freehold_likelihood FLOAT64,
  asking_price_gbp FLOAT64,
  broker STRING,
  last_title_check_date DATE,
  updated_at TIMESTAMP,
  updated_by STRING,
  created_at TIMESTAMP
);
