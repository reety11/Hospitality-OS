CREATE TABLE IF NOT EXISTS `{{dataset_id}}.pubs_voa_ratinglist` (
  list_year STRING,
  billing_authority_code STRING,
  billing_authority_name STRING,
  assessment_reference STRING,
  hereditament_address STRING,
  postcode STRING,
  primary_description STRING,
  secondary_description STRING,
  rateable_value INT64,
  effective_date DATE,
  list_alteration_date DATE
);
