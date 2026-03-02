# Hospo‑OS — Xero Connector Build Spec (v0.1)
**Audience:** Coding agent (Codex)  
**Status:** Implementation-ready (mock-first)  
**Integration type:** OAuth2 + Read-only API pulls  
**Purpose:** Feed Hospo‑OS canonical warehouse with accounting truth for **Virtual Controller + Overheads monitoring** while remaining **read-only**.

---

## 0) How this fits the Hospo‑OS architecture (plain English)
Hospo‑OS has a **canonical data model** in BigQuery (the warehouse).  
A *connector* is a small subsystem that:
1) **authenticates** to a third-party system (Xero),
2) **pulls raw data** on a schedule / backfill,
3) **stores raw payloads** in GCS for audit/replay,
4) **transforms** those payloads into **Hospo‑OS canonical tables** in BigQuery,
5) emits **events** that agents can consume (deterministic-first).

> Read-only means: no creating bills, no sending payments, no posting journals.

Canonical constraints to obey:
- Dataset-per-tenant (see `docs/decisions_log.md` D‑006 and onboarding PRD data_contracts).
- Secrets/tokens in Secret Manager; only secret refs in DB.
- Every output must have an “as-of” timestamp recorded and shown in user-facing messages.

---

## 1) Canonical source files (must read)
- Onboarding PRD: `prds/prd_onboarding_v0.1.2.json`
  - Connector contract section includes Xero required outputs.
- Virtual Controller PRD: `prds/prd_virtual_controller_v0.1.json`
- Onboarding config schema: `docs/schemas/onboarding_config.schema.latest.json`
- Tenant/site config schemas: `docs/schemas/tenant_config.schema.latest.json`, `docs/schemas/site_config.schema.latest.json`
- Event envelope schema: `docs/schemas/event_envelope.schema.json`
- Event taxonomy: `docs/event_taxonomy.yaml` (ledger.snapshot.ready, vat.period.updated, etc.)
- Security: `docs/security_privacy.md`
- RBAC: `docs/rbac_matrix.md`

---

## 2) Scope (v0.1)
### Must (v0.1)
**Auth + health**
- OAuth2 auth start + callback endpoints.
- Token storage (Secret Manager).
- Connector health check (sample read).
- Populate `onboarding_connector_status`.

**Data pulls**
- Contacts (suppliers/customers) → for supplier mapping hygiene.
- Bills (Accounts Payable) + line items.
- Tracking categories (if enabled in Xero org).
- Minimal ledger snapshot (Trial Balance or P&L summary) stored as snapshot in GCS + index row in BQ.
- Bank balances snapshots (daily).
- VAT position snapshot (at least daily; more often near due date).

### Should (v0.1)
- Download bill attachments (PDFs) if available and store to GCS for evidence.
- Use Xero deep links as secondary evidence (never instead of evidence storage when attachments exist).
- Incremental sync using updated_at / modified headers.

### Explicitly out of scope (v0.1)
- Any write-back to Xero (create/update bills, payments, contacts, journals).
- Tax advice beyond surfacing evidence + “check with accountant”.
- Real-time accounting (Xero is not real-time).

---

## 3) Connector lifecycle & jobs
### 3.1 Auth flow (OAuth2)
**Endpoints required (web app component):**
- `GET /connectors/xero/oauth/start?tenant_id=...`  
  - Generates state param (CSRF), stores pending auth record.
  - Redirects user/provider to Xero consent screen.
- `GET /connectors/xero/oauth/callback`  
  - Validates state, exchanges code for tokens.
  - Stores tokens in Secret Manager.
  - Writes/updates `onboarding_connector_status` row:
    - connector_name="xero"
    - external_account_id = Xero tenant/org id (the stable identifier you receive)
    - status="authenticated"
    - secret_ref = Secret Manager resource path
  - Emits event `ledger.snapshot.ready` only AFTER first successful backfill (not on auth).

**Scopes:**
- Read-only scopes only. Use the minimum scopes required by the endpoints you call.

> IMPORTANT: Code must support per-tenant multi-org if needed, but v0.1 can assume 1 Xero org per tenant unless configured otherwise.

### 3.2 Backfill job (onboarding)
Triggered by onboarding workflow `WF-ONB-BACKFILL` and config:
- `tenant_config.agents.onboarding.backfill.xero_months` (default 12)

Backfill steps:
1) Determine date range: now minus xero_months → now.
2) Pull contacts, tracking categories, bills (+ lines), and at least one ledger snapshot.
3) Pull bank balances snapshot as-of “now”.
4) Pull VAT position snapshot (current period if available).
5) Update `onboarding_connector_status`:
   - status="backfill_complete" if all required outputs succeeded
   - last_success_at, last_checked_at
6) Emit events:
   - `ledger.snapshot.ready` (payload references snapshot id + gcs_uri)
   - `vat.period.updated` (payload references vat snapshot row)

### 3.3 Incremental sync (BAU)
Schedule: hourly or daily depending on cost. Default v0.1 recommendation:
- Bills/contacts: hourly (lightweight) or 2–4x/day
- Bank balance: daily (morning)
- VAT snapshot: daily (morning) + extra runs near due date (optional)

Store per-entity cursors:
- either in `onboarding_connector_status` metadata column, or
- a dedicated `connector_cursors` table (recommended).

---

## 4) Storage & BigQuery tables
### 4.1 Raw zone (GCS) — mandatory
For every API response batch:
- store raw JSON to:
  `gs://<raw_bucket>/tenants/<tenant_id>/raw/xero/<entity>/<YYYY-MM-DD>/<run_id>.json`

For any attachments (PDF):
- store to:
  `gs://<raw_bucket>/tenants/<tenant_id>/raw/xero/attachments/<bill_id>/<filename>.pdf`

### 4.2 BQ index tables (recommended)
Create per-tenant dataset tables (dataset-per-tenant). Minimum index tables:

**raw_xero_runs**
- tenant_id STRING
- run_id STRING
- started_at TIMESTAMP
- finished_at TIMESTAMP
- status STRING (success|partial|failed)
- error_summary STRING
- raw_gcs_prefix STRING

**raw_xero_contacts_index**
- tenant_id STRING
- xero_contact_id STRING
- updated_at TIMESTAMP
- raw_gcs_uri STRING
- idempotency_key STRING  (tenant_id + contact_id + updated_at)

**raw_xero_bills_index**
- tenant_id STRING
- xero_bill_id STRING
- updated_at TIMESTAMP
- bill_status STRING
- bill_date DATE
- due_date DATE
- contact_id STRING
- currency STRING
- total NUMERIC
- raw_gcs_uri STRING
- idempotency_key STRING (tenant_id + bill_id + updated_at)

**raw_xero_ledger_snapshots_index**
- tenant_id STRING
- snapshot_id STRING
- snapshot_type STRING (trial_balance|pnl|balance_sheet)
- period_start DATE
- period_end DATE
- as_of TIMESTAMP
- raw_gcs_uri STRING
- idempotency_key STRING (tenant_id + snapshot_type + period_end + as_of)

**raw_xero_vat_index**
- tenant_id STRING
- vat_period_id STRING
- as_of TIMESTAMP
- raw_gcs_uri STRING
- idempotency_key STRING (tenant_id + vat_period_id + as_of)

### 4.3 Canonical tables this connector must populate
These already exist in PRDs (create them if missing):

**onboarding_connector_status** (from onboarding PRD)

**bank_balance_snapshots** (from Virtual Controller PRD data_contracts)
Minimum columns:
- tenant_id STRING
- account_id STRING
- as_of TIMESTAMP
- balance_gbp NUMERIC
- source_system STRING ("xero")
- source_record_id STRING (e.g. xero bank summary id or composite)
Optional columns:
- account_name STRING
- currency STRING
- raw_gcs_uri STRING

**vat_periods** and **vat_snapshots** (from Virtual Controller PRD)
Minimum vat_periods:
- tenant_id STRING
- vat_period_id STRING
- period_start DATE
- period_end DATE
- due_date DATE
- filing_frequency STRING
- scheme STRING
Optional:
- source_system/source_record_id

Minimum vat_snapshots:
- tenant_id STRING
- vat_period_id STRING
- snapshot_source STRING ("xero_authoritative")
- as_of TIMESTAMP
- net_vat_position_gbp NUMERIC
- evidence_link STRING (signed URL to raw snapshot or PDF)
- source_system STRING ("xero")
- source_record_id STRING

**(Optional but recommended)** bills/contacts canonicalization
If you want Xero bills to feed overhead monitoring, implement one of:

**Path A (preferred): map bills → invoice_headers/invoice_lines**
- Create an `invoice_ingest_event` per bill update (source_system="xero", source_record_id=xero_bill_id).
- Create `invoice_documents` pointing to raw JSON or to bill attachment PDF in GCS.
- Write `invoice_headers` + `invoice_lines` using Xero structured fields.
- Set extraction_confidence=1.0 (because source is structured) but still run deterministic validation.

**Path B: keep bills separate** (then overhead monitor can be extended later)
- Create `xero_bills` and `xero_bill_lines` tables for later.

v0.1 recommendation: implement Path A if time allows, otherwise Path B.

---

## 5) Idempotency (non-negotiable)
Idempotency rules:
- Every pulled object must have a deterministic idempotency_key:
  - Xero object id + updated_at (+ tenant_id)
- All BigQuery writes MUST be UPSERT/MERGE based on:
  - primary keys, plus updated_at where relevant
- Webhook retries / job retries must not duplicate rows.

---

## 6) Event emission
Emit events using `docs/schemas/event_envelope.schema.json`.

Minimum events:
- `ledger.snapshot.ready` when a new snapshot is stored.
- `vat.period.updated` when VAT period/snapshot updates.

Event envelope requirements:
- idempotency_key must be stable across retries.
- payload must include:
  - references to BQ rows and/or GCS URIs
  - as_of timestamps

---

## 7) Error handling & degraded modes
- If auth fails → set connector_status.status="auth_failed" + failure_reason
- If some entities fail during backfill → status="partial", keep retryable marker
- If rate-limited → exponential backoff with cap; record in run log
- If currency not GBP:
  - store native currency values,
  - compute GBP only if you have a deterministic FX source (Xero rate or config),
  - otherwise open clarification task and mark low confidence.

---

## 8) Tests (must exist before “passes”)
Mock-first is mandatory.
Create fixtures for:
- contacts (duplicates, near-duplicates)
- bills (multi-line, credit note style, missing due date)
- tracking categories present/absent
- VAT snapshot structure
- bank balance snapshot

Contract tests:
- schema validation for event envelope
- idempotent MERGE tests (same payload twice → no dupes)
- backfill range tests (xero_months respected)

---

## 9) Operator-visible “as of” timestamp rule
Any Virtual Controller alert or dashboard metric derived from Xero data MUST include:
- “Data updated as of: <timestamp>”
This is a UX contract to prevent trust erosion.

---
