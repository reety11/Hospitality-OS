CREATE TABLE IF NOT EXISTS `{{dataset_id}}.pubs_company_candidates` (
  candidate_id STRING NOT NULL,
  premises_id STRING NOT NULL,
  licence_holder_name STRING,
  candidate_company_number STRING,
  candidate_company_name STRING,
  candidate_company_status STRING,
  candidate_address_snippet STRING,
  candidate_score_rule_based FLOAT64,
  source_run_id STRING,
  company_name STRING,
  company_number STRING,
  match_method STRING,
  score FLOAT64,
  evidence JSON,
  created_at TIMESTAMP
);
