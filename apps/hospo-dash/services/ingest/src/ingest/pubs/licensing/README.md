# Licensing ingest module

This module provides config-driven CSV licensing-register ingestion for London borough sources.

## Normalized schema: `pubs_raw_licences`

Each normalized record maps to the BigQuery table schema in `../sql/pubs_raw_licences.sql`:

- `licensing_authority` (`STRING`, required): borough licensing authority name.
- `premises_name` (`STRING`): normalized premises trading name.
- `address_full` (`STRING`): normalized single-line address from one or more source columns.
- `postcode` (`STRING`): normalized UK postcode (`OUTWARD INWARD` when valid).
- `licence_holder_name` (`STRING`): licence holder/trading entity name.
- `licence_status` (`STRING`): normalized status text (optionally mapped from source text).
- `licence_ref` (`STRING`, nullable): licence reference when provided.
- `last_updated` (`STRING`, nullable): source "last updated" value when provided.
- `source_url` (`STRING`): source CSV URL used for ingestion.
- `row_hash` (`STRING`, required): deterministic SHA-256 over normalized authority/name/address/postcode/holder/status/ref.
- `raw_row_json` (`JSON`): original source row payload for audit/debug.
- `ingested_at` (`TIMESTAMP`, required): ingestion timestamp in UTC.
- `source_run_id` (`STRING`, required): ingestion run identifier.
