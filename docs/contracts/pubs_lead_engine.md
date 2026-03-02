# Pubs lead engine contract

This document defines the current pubs lead-engine contract for this repository.
It is for internal/personal lead generation workflows only.

## Core entities

- **Premises**: a physical pub venue candidate in London.
- **Operator**: the trading business that appears to run a premises.
- **Owner**: a legal company entity that may own/operate one or more premises.

## Contracted tables

### Raw ingest layer

- `pubs_raw_osm`: raw OSM records.
- `pubs_raw_fhrs`: raw Food Hygiene Rating Scheme records.
- `pubs_raw_licences`: raw borough licensing register records.

### Canonical premises layer

- `pubs_premises`: canonical premises record used downstream.
- `pubs_premises_sources`: mapping between canonical premises and source records.

### Matching and ownership layer

- `pubs_company_candidates`: candidate company matches for premises.
- `pubs_premises_company_links`: accepted premises-to-company links.
- `pubs_companies`: canonical company records.

### Signals, ranking, and notes layer

- `pubs_signals`: normalized lead signals and evidence fields.
- `pubs_rankings`: lead ranking outputs and score breakdown.
- `pubs_lead_notes`: operator notes/tags for manual lead management.

## Pipeline overview

1. **Raw ingest**: capture source payloads into raw tables with minimal transformation.
2. **Canonicalization**: map source records into `pubs_premises` and source-link tables.
3. **Matching**: generate and curate operator/owner candidates and company links.
4. **Ranking**: compute signals and write ranked lead outputs.
5. **UI consumption**: read ranked leads, notes, and evidence for analyst workflows.

## Local run (current repo workflow)

1. Set env vars used by ingest BigQuery wiring:
   - `BQ_PROJECT`
   - `BQ_DATASET`
   - `BQ_LOCATION` (for example `EU`)
2. Ensure the pubs tables exist (idempotent):

```bash
python - <<'PY'
from google.cloud import bigquery
from ingest.pubs.bq_schema import ensure_pubs_tables
import os

client = bigquery.Client(project=os.environ["BQ_PROJECT"])
dataset_id = f"{os.environ['BQ_PROJECT']}.{os.environ['BQ_DATASET']}"
ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=os.environ["BQ_LOCATION"])
PY
```

3. Use `make check` before committing changes.

## Adding a borough licensing source

1. Copy an existing source stanza in `services/ingest/src/ingest/pubs/config/licensing_sources.json`.
2. Set `sourceId`, `licensingAuthority`, and the CSV `sourceUrl`.
3. Provide `columnMapping` for required normalized fields, using either `address_full` or `address_lines`.
4. Add any borough-specific `transforms.status_map` entries needed to normalize local status values.
5. Add a matching fixture CSV under `services/ingest/src/ingest/pubs/licensing/fixtures/` that uses the exact source headers.
6. Extend/adjust licensing unit tests under `services/ingest/tests/test_pubs_licensing_*.py` and run `make check`.
