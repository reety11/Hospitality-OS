# Pubs pipeline runbook

This runbook covers local execution of the pubs lead pipeline and common operator fixes.

## Required env vars

Set these for all runs:

- `BQ_PROJECT`: GCP project that hosts the BigQuery dataset.
- `BQ_DATASET`: BigQuery dataset for pubs tables (for example `hospo_raw`).
- `BQ_LOCATION`: BigQuery location (for example `EU`).

Set this when the `companies` step is enabled (default full pipeline includes it):

- `COMPANIES_HOUSE_API_KEY`: Companies House API key.

Set this when running VOA staging ingest:

- `VOA_GCS_URI`: `gs://` prefix (or explicit object path) for VOA CSV/CSV.GZ files.

## Local run

Run from `services/ingest`:

```bash
cd services/ingest

export BQ_PROJECT="your-project"
export BQ_DATASET="hospo_raw"
export BQ_LOCATION="EU"
export COMPANIES_HOUSE_API_KEY="..."

python -m ingest.pubs.jobs.run_pubs_pipeline --dry-run
python -m ingest.pubs.jobs.run_pubs_pipeline
```

Default step order:

1. `ensure`
2. `osm`
3. `fhrs`
4. `licensing`
5. `canonical`
6. `signals`
7. `companies`
8. `ranking`

## Run individual steps

### Option A: use pipeline step filtering

Use `PUBS_PIPELINE_STEPS` as a comma-separated list:

```bash
# Re-run only failing ingest + downstream steps.
PUBS_PIPELINE_STEPS="fhrs,licensing,canonical,signals,companies,ranking" \
python -m ingest.pubs.jobs.run_pubs_pipeline

# Run a single step.
PUBS_PIPELINE_STEPS="ranking" python -m ingest.pubs.jobs.run_pubs_pipeline
```

### Option B: run one module directly

```bash
python -m ingest.pubs.jobs.ingest_osm_pubs
python -m ingest.pubs.jobs.ingest_fhrs_pubs
python -m ingest.pubs.jobs.ingest_licensing_registers
python -m ingest.pubs.jobs.ingest_voa_ratinglist
python -m ingest.pubs.jobs.build_premises_canonical
python -m ingest.pubs.jobs.build_premises_signals
python -m ingest.pubs.jobs.find_company_candidates
python -m ingest.pubs.jobs.match_companies
python -m ingest.pubs.jobs.enrich_companies
python -m ingest.pubs.jobs.compute_pub_rankings
```

## Useful optional env vars

- `PUBS_PIPELINE_STEPS`: subset of `ensure,osm,fhrs,licensing,canonical,signals,companies,ranking`.
- `VOA_GCS_URI`: GCS URI used by `python -m ingest.pubs.jobs.ingest_voa_ratinglist`.
- `LICENSING_SOURCES`: run only specific borough sources, e.g. `camden,ealing`.
- `LICENSING_STRICT`: `true` to fail fast on any source error (default resilient mode).
- `LICENSING_TIMEOUT_S`: per-source licensing CSV timeout (default `30`).
- `FHRS_PAGE_SIZE`: FHRS page size (default `500`).
- `FHRS_BUSINESS_TYPE_ID`: FHRS business type filter (default pub id `7843`).
- `CH_MAX_RPS`: Companies House request rate cap (default `2.0`).
- `CH_REQUEST_TIMEOUT_S`: Companies House request timeout seconds (default `30`).
- `CH_CACHE_DIR`: custom cache dir for Companies House responses.
- `CH_CANDIDATES_MAX_PER_PREMISES`: cap candidates per premises before matching.
- `COMPANY_MATCH_MIN_SCORE`: minimum score for accepted company link.
- `COMPANY_MATCH_TIE_DELTA`: tie window for deterministic/LLM tie-break.
- `LLM_MATCHING_ENABLED`: `true` to enable tie-break adapter path.

## VOA rating list ingest format

The VOA loader writes into `pubs_voa_ratinglist` and expects CSV headers (or column order) matching:

- `list_year` (`STRING`)
- `billing_authority_code` (`STRING`)
- `billing_authority_name` (`STRING`)
- `assessment_reference` (`STRING`)
- `hereditament_address` (`STRING`)
- `postcode` (`STRING`)
- `primary_description` (`STRING`)
- `secondary_description` (`STRING`)
- `rateable_value` (`INT64`)
- `effective_date` (`DATE`, `YYYY-MM-DD`)
- `list_alteration_date` (`DATE`, `YYYY-MM-DD`)

Example:

```bash
VOA_GCS_URI="gs://your-bucket/voa/non_domestic_2026" \
python -m ingest.pubs.jobs.ingest_voa_ratinglist
```

## Troubleshooting

### Overpass timeouts (OSM)

Symptoms:

- `Overpass request failed after retries`
- `Overpass HTTP request failed`

Fixes:

1. Retry only OSM and downstream: `PUBS_PIPELINE_STEPS="osm,canonical,signals,companies,ranking" ...`.
2. Confirm local network egress and DNS to `overpass-api.de`.
3. If Overpass is unstable, re-run later and keep other steps disabled until OSM succeeds.

### FHRS pagination issues

Symptoms:

- FHRS step stalls or errors while paging establishments.
- Validation errors from malformed page payloads.

Fixes:

1. Reduce page size and retry:

```bash
FHRS_PAGE_SIZE=200 PUBS_PIPELINE_STEPS="fhrs,canonical,signals,companies,ranking" \
python -m ingest.pubs.jobs.run_pubs_pipeline
```

2. Verify `FHRS_BUSINESS_TYPE_ID` is a positive integer (default `7843`).
3. If only FHRS failed, re-run from `fhrs` onward instead of full pipeline.

### Borough CSV schema drift (licensing)

Symptoms:

- Missing-column errors during licensing normalization.
- `Unknown licensing source IDs: ...`.

Fixes:

1. Run only known-good boroughs via `LICENSING_SOURCES` while fixing mappings.
2. Check current headers in the borough CSV against `services/ingest/src/ingest/pubs/config/licensing_sources.json`.
3. Update `columnMapping` for changed column names and status mappings.
4. Re-run licensing only:

```bash
PUBS_PIPELINE_STEPS="licensing" python -m ingest.pubs.jobs.run_pubs_pipeline
```

5. Then run downstream rebuild:

```bash
PUBS_PIPELINE_STEPS="canonical,signals,companies,ranking" \
python -m ingest.pubs.jobs.run_pubs_pipeline
```

### Companies House rate limits

Symptoms:

- `Companies House HTTP request failed`
- `429` responses or very slow completion in companies steps.

Fixes:

1. Lower request rate:

```bash
CH_MAX_RPS=1.0 PUBS_PIPELINE_STEPS="companies,ranking" \
python -m ingest.pubs.jobs.run_pubs_pipeline
```

2. Ensure `COMPANIES_HOUSE_API_KEY` is set and valid.
3. Keep cache enabled (`CH_CACHE_DIR` optional) to avoid repeating identical lookups.

## Updating borough licensing mappings after CSV schema changes

1. Open `services/ingest/src/ingest/pubs/config/licensing_sources.json`.
2. Find the affected `sourceId` and update `columnMapping` to the new header names.
3. Keep required fields mapped: `premises_name`, `postcode`, `licence_holder_name`, `licence_status`, and either `address_full` or `address_lines`.
4. Update `transforms.status_map` for any new status values.
5. Update or add the matching fixture CSV in `services/ingest/src/ingest/pubs/licensing/fixtures/`.
6. Run `make check`, then rerun the licensing step.
