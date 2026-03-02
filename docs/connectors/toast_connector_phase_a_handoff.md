# Toast Connector — Phase A Handoff (Analysis Only)
Date: 2026-02-04
Owner: Codex
Scope: Read-only analysis + concrete implementation checklist for subagent

## 1) Source of truth
- PRD pointer: `connector/toast_connector_docs/prds/prd_toast_connector.json`
  - Latest: `connector/toast_connector_docs/prds/prd_toast_connector_v0.1.2.json`
- Build plan pointer: `connector/toast_connector_docs/build_plans/build_plan_toast_connector.json`
  - Latest: `connector/toast_connector_docs/build_plans/build_plan_toast_connector_v0.1.2.json`
- Mapping + API refs (pinned):
  - `connector/toast_connector_docs/docs/connectors/toast/toast_to_canonical_mapping_v0_1_2.md`
  - `connector/toast_connector_docs/docs/connectors/toast/toast_api_refs_addendum_v0_1_2.md`
- Toast DDL (doc copy):
  - `connector/toast_connector_docs/docs/connectors/toast/bigquery_ddl_toast_connector_v0_1.sql`

## 2) Gaps to resolve before build
### Gap A — Site config schema lacks Toast identifiers
`docs/schemas/site_config.schema.v0.9.json` has no Toast fields.

**Decision (chosen):** Add Toast identifiers to site config.

**Proposed fields**
- `toast_restaurant_guid` (string)
- `toast_restaurant_external_id` (string)
- `time_zone` (string)
- `closeout_hour` (integer 0–12)

### Gap B — Core schema mismatch with Toast DDL
`hospo_os/virtual_controller/bq.py` defines minimal `sales_daily` + `covers_daily` only:
- `sales_daily`: tenant_id, site_id, service_date, net_sales_gbp, source_system, source_record_id, captured_at
- `covers_daily`: tenant_id, site_id, service_date, covers, source_system, source_record_id, captured_at

Toast DDL expects additional fields:
- `sales_daily`: gross_sales_gbp, refunds_gbp, tips_gbp, as_of, raw_gcs_uri, computed_at
- `covers_daily`: as_of, computed_at, covers_source_note

**Decision (chosen):** Expand core schema to include Toast DDL fields.

### Gap C — Toast tables not in core
Toast plan expects:
- `sales_by_daypart`
- `labour_hours_daily` (optional / capability-gated)

These are not present in core BQ table registry.

**Decision (chosen):** Add both to core (or include in connectors BQ apply scope).

### Gap D — DDL not integrated into main repo
Toast DDL exists in `connector/` docs only; not wired into main `infra/terraform` or DDL apply.

**Decision:** Add Toast DDL + schemas to main repo and DDL apply workflow.

### Gap E — No Toast connector module
Only `hospo_os/connectors/xero` exists.

**Decision:** Create `hospo_os/connectors/toast` module, mirroring Xero structure.

## 3) Build checklist for subagent (maps to build plan TC-001..TC-011)
### TC-001 Scaffold + healthcheck
- Create module `hospo_os/connectors/toast/`
- Implement connector health check handler
- Register in any connector registry if present

### TC-002 BQ DDL apply (shared + toast)
- Add Toast DDL file into `hospo_os_telegram_first_v0_1/docs/connectors/toast/`
- Add schema jsons under `infra/terraform/schemas/`:
  - `raw_toast_checks_index.json`
  - `raw_toast_runs.json`
  - `sales_by_daypart.json`
  - `labour_hours_daily.json`
  - (ensure `sales_daily` + `covers_daily` updated if expanded)
- Ensure DDL apply workflow includes Toast DDL

### TC-003 Auth strategy + Secret Manager
- Implement login: `POST /authentication/v1/authentication/login`
- Store secrets in Secret Manager (clientId/clientSecret/accessToken)
- Add connector_status updates

### TC-004 Backfill + raw GCS + MERGE
- Backfill N days using `tenant_config.agents.onboarding.backfill.toast_days`
- Store raw payloads under `gs://<raw_bucket>/tenants/<tenant_id>/raw/toast/...`
- Populate `raw_toast_checks_index` + aggregates
- Ensure idempotent MERGE on re-run

### TC-005 Service date canonicalization
- Prefer `order.businessDate`
- Fallback to closeout logic using site_config.closeout_hour + time_zone
- Tests for late-night close

### TC-006 Incremental sync
- Cursor based on `order.modifiedDate` (or check.modifiedDate fallback)
- Overlap window with idempotent merge

### TC-007 Daypart derivation
- Use `site_config.service_windows` to classify checks by closedDate local time
- Populate `sales_by_daypart`

### TC-008 Covers extraction
- Sum `order.numberOfGuests` per service_date
- If missing, set covers NULL and `covers_source_note='unavailable'`

### TC-009 Labour hours daily (capability-gated)
- If Labor API enabled, aggregate hours by service_date
- Otherwise set capability flag `labour_supported=false`

### TC-010 Rate limiting + retries
- 429/5xx exponential backoff + jitter
- Idempotency under retries via idempotency_key

### TC-011 Mock-first contract tests + live test harness
- Fixtures for refunds/voids, missing guests, late-night close
- Contract test validates aggregate sums
- Write runbook for live testing

## 4) Files to update (explicit)
- `docs/schemas/site_config.schema.v0.9.json` (+ pointer if new version)
- `hospo_os/virtual_controller/bq.py` (expand `sales_daily`, `covers_daily`; add `sales_by_daypart`, `labour_hours_daily`)
- `infra/terraform/schemas/*.json` for new tables
- `docs/connectors/toast/*` for DDL and mapping
- `hospo_os/connectors/toast/*` module
- Tests: `hospo_os/tests/*` for BQ contract and covers/sales ingest

## 5) Constraints / assumptions
- Mock-first build is acceptable until Toast test org available.
- Auth uses Toast machine client login (per addendum).
- Covers derived only from `order.numberOfGuests` (no inference).
- PII is stripped; raw payloads stored privately.

## 6) Ready-to-assign questions (if any)
- Should `sales_daily.refunds_gbp` remain NULL in v0.1?
- Whether `sales_by_daypart` is required in demo output or can be optional.
- Confirm whether `site_config` should store restaurant IDs in a `connectors.toast` sub-object or top-level.

