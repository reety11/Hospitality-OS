# Hospo‑OS — Connector Interface Contract (v0.1)
**Date:** 2026-01-31  
**Audience:** Coding agent(s) implementing connectors (Xero, Toast, etc.)  
**Goal:** Make connectors plug‑compatible and reduce interpretation.

This contract defines **how a connector must behave** in Hospo‑OS:
- auth lifecycle
- backfill + incremental sync
- raw storage + canonical writes
- idempotency + retries
- observability
- standard run logs + health

> Canonical principle: **Deterministic first**. Connectors should not rely on LLMs. Their job is to deliver clean, structured data into the warehouse.

---

## 1) Terms (plain English)
- **Connector**: code module that talks to an external system (e.g. Xero, Toast).
- **External system**: the third‑party platform being integrated.
- **Tenant**: a client business.
- **Site**: a restaurant location.
- **Dataset-per-tenant**: BigQuery dataset is isolated per tenant.
- **Raw zone**: immutable store of payloads in GCS for audit/replay.
- **Canonical zone**: standard Hospo‑OS tables used by agents.

---

## 2) Standard connector capabilities
A connector MUST declare which capability set(s) it implements:

- `oauth2_authorization_code` (auth start + callback)
- `api_key` (static secret)
- `webhook_ingest` (optional)
- `scheduled_pull` (backfill + incremental)
- `file_ingest` (optional)

In v0.1:
- Xero uses `oauth2_authorization_code` + `scheduled_pull`
- Toast uses `api_key`/vendor auth (per Toast docs) + `scheduled_pull`

---

## 3) Standard tables every connector must use
Every connector MUST write/update at least these shared tables (per tenant dataset):

### 3.1 `onboarding_connector_status`
One row per (tenant_id, connector_name, site_id optional).

Minimum required columns:
- tenant_id STRING
- connector_name STRING
- site_id STRING NULLABLE
- external_account_id STRING NULLABLE
- status STRING  (e.g., unauthenticated|authenticated|backfill_running|backfill_complete|healthy|degraded|failed)
- last_checked_at TIMESTAMP NULLABLE
- last_success_at TIMESTAMP NULLABLE
- failure_reason STRING NULLABLE
- secret_ref STRING NULLABLE (Secret Manager resource name)
- metadata JSON NULLABLE

### 3.2 `connector_runs`
One row per connector run (backfill or incremental).

Minimum:
- tenant_id STRING
- connector_name STRING
- run_id STRING
- run_type STRING (backfill|incremental|health_check)
- started_at TIMESTAMP
- finished_at TIMESTAMP NULLABLE
- status STRING (success|partial|failed)
- error_summary STRING NULLABLE
- raw_gcs_prefix STRING NULLABLE
- metrics JSON NULLABLE

### 3.3 `connector_cursors`
Stores incremental sync cursors per entity.

Minimum:
- tenant_id STRING
- connector_name STRING
- site_id STRING NULLABLE
- entity_name STRING
- cursor_type STRING (timestamp|opaque|page_token)
- cursor_value STRING
- updated_at TIMESTAMP

---

## 4) Required connector functions (implementation contract)
Implement these functions with identical semantics for all connectors.

### 4.1 `auth_start(tenant_id, site_id?, user_context) -> redirect_url`
- Creates a pending auth record and CSRF state.
- Returns the external auth URL.
- Updates `onboarding_connector_status.status` to `auth_pending`.

### 4.2 `auth_callback(request) -> AuthResult`
- Validates state.
- Exchanges code for tokens.
- Stores tokens in Secret Manager.
- Writes `secret_ref` into `onboarding_connector_status`.
- Does NOT mark backfill complete.

### 4.3 `health_check(tenant_id, site_id?) -> HealthResult`
- Performs a cheap read (e.g. get org info / list restaurants).
- Updates `onboarding_connector_status`:
  - `status` = healthy|degraded|failed
  - `last_checked_at`, and `failure_reason` if not healthy

### 4.4 `backfill(tenant_id, site_id?, range_config) -> RunResult`
- Pulls required entities for the configured date range.
- Writes raw payloads to GCS (immutable).
- Upserts canonical tables in BQ (deterministic).
- Updates cursors to a “current” watermark.
- Updates `onboarding_connector_status.status`:
  - `backfill_running` → `backfill_complete` when required outputs succeed
- Emits events only after successful writes.

### 4.5 `incremental_sync(tenant_id, site_id?) -> RunResult`
- Uses `connector_cursors` to pull changes since last cursor.
- Uses overlap window if needed (e.g., last 48h) but is idempotent.
- Writes raw payloads to GCS.
- Upserts canonical tables in BQ.
- Updates cursors.

---

## 5) Raw payload storage (GCS) — mandatory
Every connector MUST store raw payloads for:
- auditability
- replay/debugging
- “no hallucination” evidence

Standard path template:
`gs://{RAW_BUCKET}/tenants/{tenant_id}/raw/{connector_name}/{entity_name}/{YYYY-MM-DD}/{run_id}.json`

If the connector ingests binary evidence (PDFs, audio, images), store to:
`gs://{RAW_BUCKET}/tenants/{tenant_id}/raw/{connector_name}/attachments/{external_object_id}/{filename}`

Rules:
- do not rely on temporary external URLs (e.g., Telegram file links)
- bucket must be private
- dashboard access via short‑TTL signed URLs

---

## 6) BigQuery writes (canonical zone)
Rules:
- Write through MERGE/UPSERT only (idempotent).
- Every record MUST have:
  - `source_system` (connector_name)
  - `source_record_id` (external stable identifier)
  - `as_of` timestamp (when data was true in source) or `pulled_at` (when pulled) — choose consistently per table.
- Do not “fill in” missing fields with guesses. Use NULL and a data_quality flag.

---

## 7) Idempotency & dedupe (non‑negotiable)
Connector must guarantee:
- reprocessing the same payload batch causes **no duplicate rows**
- retries (webhook retries, job retries) are safe

Standard idempotency strategy:
- index tables include `idempotency_key`:
  `{tenant_id}|{connector_name}|{entity_id}|{updated_at_or_version}`
- canonical MERGEs use stable keys (site_id, service_date, etc.)

---

## 8) Rate limiting, retries, and failure handling
- Use exponential backoff with jitter for 429/5xx.
- Cap retries (configurable).
- If partial failure:
  - keep run as `partial`
  - record which entities failed in `connector_runs.metrics`

Never silently drop data:
- record failure_reason
- keep raw run log row.

---

## 9) Observability (minimum)
- Every run writes:
  - `connector_runs` row
  - `onboarding_connector_status` updated
- Structured logs include:
  - tenant_id, connector_name, run_id, entity_name
- Emit metrics:
  - rows_upserted by table
  - api_calls count
  - latency per entity
  - rate_limit hits

---

## 10) Security baseline
- Tokens/secrets only in Secret Manager.
- Principle of least privilege scopes (read-only for v0.1).
- RBAC enforced at query surfaces; connectors write only to tenant dataset.

---

## 11) Output “as‑of” timestamp requirement (UX contract)
Any UI/Telegram message derived from connector data MUST include:
- “Data updated as of: …”

This prevents operators expecting “live” numbers when sync is delayed.

---

## 12) Implementation checklist (for a connector PR)
- [ ] Implements contract functions (auth/health/backfill/incremental).
- [ ] Uses shared tables: connector_status, connector_runs, connector_cursors.
- [ ] Stores raw payloads in GCS.
- [ ] Idempotent MERGE tests.
- [ ] Fixtures for typical + edge cases.
- [ ] Health check visible in Provider dashboard.

---
