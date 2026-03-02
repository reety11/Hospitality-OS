CREATE TABLE IF NOT EXISTS `{{dataset_id}}.pubs_premises_company_links` (
  link_id STRING NOT NULL,
  premises_id STRING NOT NULL,
  company_id STRING NOT NULL,
  relationship_type STRING,
  confidence_score FLOAT64,
  evidence JSON,
  linked_at TIMESTAMP,
  created_at TIMESTAMP,
  company_number STRING,
  match_method STRING,
  match_score FLOAT64,
  match_explanation STRING,
  matched_at TIMESTAMP,
  source_run_id STRING
);
