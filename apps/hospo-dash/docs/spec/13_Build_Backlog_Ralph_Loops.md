# 13 — Build Backlog for Parallel Ralph Loops (Orchestrated)

This backlog is structured so multiple sub-agents can build in parallel without stepping on each other.

---

## 0) Repo structure (contract)

**Decision:** monorepo with these top-level folders:

- `/services/api-metrics` (FastAPI)
- `/services/connector-runner` (FastAPI or simple CLI)
- `/services/warehouse-transforms` (Dataform or dbt project)
- `/apps/web-dashboard` (Next.js)
- `/infra` (IaC later; for now gcloud runbook)

Contracts folder (owned by orchestrator):
- `/contracts`
  - `canonical_schemas.md` (copy from doc 02)
  - `metrics_api_contract.json` (OpenAPI or JSON Schema)
  - `event_contracts.md` (Pub/Sub messages)

---

## 1) Workstreams / sub-agent assignment

- **A (Infra/GCP)**: stories A1–A8
- **B (Auth/Tenant)**: stories B1–B9
- **C (Connector framework)**: stories C1–C8
- **D (Toast connector)**: stories D1–D8
- **E (OpenTable connector)**: stories E1–E6
- **F (Xero connector)**: stories F1–F6
- **G (Warehouse transforms)**: stories G1–G10
- **H (Metrics API)**: stories H1–H12
- **I (Frontend)**: stories I1–I14
- **J (Observability/Ops)**: stories J1–J6

---

## 2) API contract (must be stable early)

All dashboard pages must be powered by these endpoints.

### 2.1 Overview
`GET /v1/metrics/overview?range=today|yesterday|last7|last28|mtd&location_id=<optional>`

Response:
```json
{
  "range": "today",
  "org_id": "uuid",
  "location_scope": {"mode":"ALL"|"ONE","location_id":null},
  "last_updated": {
    "sales_utc": "2026-02-06T12:15:00Z",
    "bookings_utc": "2026-02-06T12:15:00Z",
    "finance_utc": "2026-02-06T04:35:00Z"
  },
  "kpis": {
    "net_sales_minor": 123456,
    "covers": 210,
    "avg_check_minor": 587,
    "booked_covers_remaining": 98,
    "labour_cost_pct": 0.312
  },
  "today_on_track": {
    "series": [
      {"slot_start_utc":"2026-02-06T08:00:00Z","net_sales_minor":1234,"covers":3}
    ],
    "comparison": {"vs_last4_same_weekday_pct": 0.08}
  },
  "alerts": [
    {"code":"NO_SHOW_SPIKE","severity":"WARN","message":"No-shows are high today vs last 4 weeks."}
  ]
}
```

### 2.2 Sales
- `GET /v1/metrics/sales/trend?range=...&grain=day|week&location_id=...`
- `GET /v1/metrics/sales/top-items?range=...&rank=revenue|quantity&limit=10&location_id=...`

### 2.3 Reservations
- `GET /v1/metrics/reservations/summary?range=...&location_id=...`
- `GET /v1/metrics/reservations/pacing?date=YYYY-MM-DD&location_id=...`

### 2.4 Labour
- `GET /v1/metrics/labour/summary?range=...&location_id=...`

### 2.5 Finance
- `GET /v1/metrics/finance/summary?range=last28|mtd&location_id=...` (finance is org-scoped by default)

---

## 3) Story format (what each Ralph loop should contain)

Each story below is written so it can be completed in one loop:
- Implement the thing
- Add tests
- Add minimal docs
- Provide a “how to run locally” snippet

---

# A — Infrastructure / GCP (Sub-agent A)

## A1 — Create foundational GCP resources (dev)
**Goal:** project has buckets, datasets, topics, service accounts as per runbook.
**Acceptance:**
- `bq ls` shows datasets raw/staging/canonical/agg
- GCS buckets exist with versioning
- Pub/Sub topics exist
- service accounts exist with correct roles

## A2 — Create Cloud Run service templates
**Goal:** create placeholders for deploying Cloud Run services/jobs via gcloud (no IaC yet).
**Acceptance:** scripts exist:
- `deploy_api_metrics.sh`
- `deploy_connector_runner.sh`
- `deploy_web_dashboard.sh`

## A3 — Secret Manager bootstrap
**Goal:** create secrets and document required secret names.
**Acceptance:** secret names match docs and services read them at runtime.

## A4 — Firestore collections bootstrap
**Goal:** create documented collection structure and indexes.
**Acceptance:** Firestore has indexes required for membership queries.

## A5 — Cloud Scheduler stub jobs created
**Goal:** scheduler jobs exist (even if endpoints not deployed yet).
**Acceptance:** `gcloud scheduler jobs list` shows intraday + nightly jobs.

## A6 — Monitoring baseline
**Goal:** basic dashboards and alert policies exist.
**Acceptance:** alert policies created (even if initially muted).

## A7 — Log-based metrics
**Goal:** create log-based metric for connector failures.
**Acceptance:** metric increments on failure logs.

## A8 — Staging/prod separation plan
**Goal:** document how to clone resources into staging/prod projects.
**Acceptance:** doc exists with exact commands and naming.

---

# B — Auth + Tenant Model (Sub-agent B)

## B1 — Firestore org/location model
Implement:
- `orgs` collection
- `locations` subcollection
**Acceptance:** CRUD works in a small admin script.

## B2 — User membership model + RBAC
Implement `org_memberships`:
- user_id, org_id, role, allowed_location_ids
**Acceptance:** API can check membership for a user.

## B3 — Firebase Auth integration (backend)
Implement JWT verification middleware in FastAPI.
**Acceptance:** protected route rejects invalid JWT, accepts valid.

## B4 — Role-based access helpers
Implement helper:
- `require_role(min_role)` or explicit role sets
**Acceptance:** endpoints enforce role rules.

## B5 — “Connect integrations” settings data model
Implement Firestore docs:
- integration status per org/location
- last sync timestamps
**Acceptance:** integration status can be read in UI.

## B6 — Admin “create org” CLI
Implement a CLI script to create:
- org
- locations
- initial owner user membership
**Acceptance:** can bootstrap a tenant without manual console work.

## B7 — Audit events table writer
Implement an audit log writer (BigQuery or Firestore).
**Acceptance:** connecting an integration writes an audit event.

## B8 — User invitation flow (phase 1 simple)
Implement invite-by-email (manual code) or “add member” by UID.
**Acceptance:** owner can add a GM user to a location.

## B9 — Delete/suspend org
Implement soft-delete org (status=SUSPENDED).
**Acceptance:** suspended org cannot log in.

---

# C — Connector Runner Framework (Sub-agent C)

## C1 — Connector runner service skeleton
A FastAPI service that can run:
- toast sync
- opentable sync
- xero sync
**Acceptance:** POST `/run` triggers a stub run and logs run_id.

## C2 — Standard run envelope + logging
Standard JSON log fields + run context.
**Acceptance:** logs contain org_id, location_id, connector, run_id.

## C3 — Cursor read/write utilities
Firestore helpers for cursors.
**Acceptance:** cursors updated atomically per run.

## C4 — Raw GCS write utility
Given payload, write to correct path convention.
**Acceptance:** file appears in bucket with correct prefix.

## C5 — BigQuery RAW loader
Append raw payload into raw tables.
**Acceptance:** raw table contains JSON payload and gcs uri.

## C6 — Retry / backoff wrapper
Implement retry policy and error classification.
**Acceptance:** unit tests for 429/5xx retry.

## C7 — Pub/Sub “ingestion.completed” event publisher
Publish event after successful load.
**Acceptance:** subscriber receives event with run_id.

## C8 — Local dev mode
Allow running connector runner locally with env vars.
**Acceptance:** can run a sync against test creds locally.

---

# D — Toast Connector (Sub-agent D)

## D1 — Toast auth module
Implement login call and token caching within run.
**Acceptance:** token obtained and reused for subsequent calls.

## D2 — Restaurant metadata sync
Call restaurants API and store timezone/closeoutHour in Firestore/BigQuery dim tables.
**Acceptance:** `dim_location` updated.

## D3 — OrdersBulk incremental sync
Implement startDate/endDate and pagination.
**Acceptance:** orders loaded into raw + canonical upserts.

## D4 — Extract canonical POS orders + checks
Parse key fields into `fact_pos_order`.
**Acceptance:** rows exist with correct business_date.

## D5 — Extract canonical POS check lines
Parse selections into `fact_pos_check_line`.
**Acceptance:** top items query returns plausible results.

## D6 — Labour timeEntries sync
Ingest time entries into `fact_labor_time_entries` (create if not already).
**Acceptance:** labour summary metrics can be computed.

## D7 — Menu metadata sync
Ingest menus into `dim_menu_item`.
**Acceptance:** line items can be mapped to item names.

## D8 — Toast connector integration tests
Smoke test against sandbox/real creds.
**Acceptance:** test job loads last 1 day without error.

---

# E — OpenTable Connector (Sub-agent E)

## E1 — OpenTable token module
Implement client_credentials token fetch.
**Acceptance:** token obtained and cached per run.

## E2 — Reservations incremental sync
Implement `/sync/v2/reservations` with updated_after + paging.
**Acceptance:** reservations upsert into `fact_reservation`.

## E3 — Reservation POS linkage fields
Parse `pos_data` and store spend/check_id fields.
**Acceptance:** reservation record contains pos_check_id when present.

## E4 — Pacing aggregates builder
Build `agg_reservations_intraday_15m`.
**Acceptance:** pacing endpoint returns slot totals.

## E5 — OpenTable connector tests
Unit tests for pagination + cursor overlap.
**Acceptance:** no duplicates after rerun.

## E6 — Multi-day forward bookings fetch
Fetch tomorrow + next 7 days for “future booked covers” widget (optional).
**Acceptance:** booked covers remaining today works and future optional works.

---

# F — Xero Connector (Sub-agent F)

## F1 — OAuth flow endpoints (API service)
Implement:
- `/integrations/xero/connect`
- `/integrations/xero/callback`
**Acceptance:** refresh token + tenant id stored for org.

## F2 — Invoices (bills) sync
Fetch ACCPAY invoices incrementally.
**Acceptance:** `fact_finance_invoice` populated.

## F3 — Invoice lines sync
Fetch invoice line items.
**Acceptance:** `fact_finance_invoice_line` populated.

## F4 — Contacts sync (optional)
Fetch contacts for vendor naming consistency.
**Acceptance:** contacts available for vendor spend views.

## F5 — Finance aggregates builder
Compute:
- bills due next 7/14
- overdue bills
- top vendors (last 28)
**Acceptance:** finance summary endpoint works.

## F6 — Xero connector tests
**Acceptance:** incremental update merges correctly.

---

# G — Warehouse Transforms (Sub-agent G)

## G1 — Create BigQuery tables with schemas
Implement DDL for all phase 1 tables.
**Acceptance:** tables exist and are partitioned + clustered.

## G2 — RAW → STAGING for Toast orders
Parse raw JSON into typed staging tables.
**Acceptance:** staging table has typed columns.

## G3 — STAGING → CANONICAL for POS orders
MERGE logic and keys.
**Acceptance:** idempotent merges.

## G4 — Build `agg_sales_daily`
Compute daily net_sales, covers, checks.
**Acceptance:** daily rows match source totals.

## G5 — Build `agg_sales_intraday_15m`
Compute 15-min slots for today.
**Acceptance:** intraday chart endpoint works.

## G6 — Build `agg_top_items_period`
Compute for today, last7, last28, mtd.
**Acceptance:** top items endpoint works for both rank modes.

## G7 — RAW → CANONICAL for OpenTable reservations
Parse fields and convert currency.
**Acceptance:** reservations table correct.

## G8 — Build reservations aggregates
`agg_reservations_intraday_15m`
**Acceptance:** pacing endpoint works.

## G9 — Finance aggregates
Compute bills due / overdue and vendor spend.
**Acceptance:** finance endpoint works.

## G10 — Data quality checks
Implement queries that flag:
- missing org_id/location_id
- negative sales totals
- timestamp anomalies
**Acceptance:** checks run nightly and alert on failure.

---

# H — Metrics API (Sub-agent H)

## H1 — FastAPI service skeleton + auth middleware
**Acceptance:** protected health endpoint.

## H2 — Overview endpoint
Backed by agg tables.
**Acceptance:** response shape matches contract.

## H3 — Sales trend endpoint
**Acceptance:** supports day/week grain.

## H4 — Top items endpoint with rank toggle
**Acceptance:** `rank=revenue|quantity` works.

## H5 — Reservations summary endpoint
**Acceptance:** returns booked/seated/no-show/cancel metrics.

## H6 — Reservations pacing endpoint
**Acceptance:** returns 15-min slots for date.

## H7 — Labour summary endpoint
**Acceptance:** returns labour %, SPLH, cost/cover where possible.

## H8 — Finance summary endpoint
**Acceptance:** returns bills due/overdue and top vendors.

## H9 — Caching layer (Redis)
**Acceptance:** today endpoints cached for 60s; cache invalidation via refresh.

## H10 — Multi-location aggregation
Support location_id optional (ALL).
**Acceptance:** correct sums.

## H11 — Error handling + typed responses
**Acceptance:** consistent error shape.

## H12 — API integration tests
**Acceptance:** tests run in CI, hit BigQuery test dataset.

---

# I — Frontend (Sub-agent I)

## I1 — Next.js skeleton + auth
Login screen and protected routes.
**Acceptance:** user can log in and see app shell.

## I2 — Global layout + nav
Left nav, top bar selectors.
**Acceptance:** matches UX spec.

## I3 — Overview page (KPI strip + alerts)
**Acceptance:** shows overview data and freshness.

## I4 — Sales page
Trend + top items with toggle.
**Acceptance:** toggle works instantly (cached).

## I5 — Reservations page
Summary + pacing heatmap.
**Acceptance:** pacing renders and is readable.

## I6 — Labour page
Summary cards + trend.
**Acceptance:** shows SPLH and labour cost %.

## I7 — Finance page
Bills due + overdue + top vendors.
**Acceptance:** works if Xero connected.

## I8 — Location selector (multi-site)
**Acceptance:** switching location updates all charts.

## I9 — Date range selector
**Acceptance:** supports today/last7/last28/mtd/custom.

## I10 — Empty states / connect prompts
**Acceptance:** pages show correct prompts when integrations missing.

## I11 — Table drilldowns
“Show table” expands and loads paginated data.
**Acceptance:** no performance degradation.

## I12 — Dashboard saved views (optional)
Save default range/toggles.
**Acceptance:** preferences stored per user.

## I13 — Visual polish pass
Typography, spacing, consistency.
**Acceptance:** “professional” feel checklist satisfied.

## I14 — Frontend tests
Smoke tests for key pages.
**Acceptance:** CI runs.

---

# J — Observability + Ops (Sub-agent J)

## J1 — Structured logging helpers
Shared logger module.
**Acceptance:** all services log consistent JSON.

## J2 — Monitoring dashboards
Create Cloud Monitoring dashboards.
**Acceptance:** dashboards visible.

## J3 — Alert policies
Create alert policies for API and ingestion failures.
**Acceptance:** alerts trigger on test conditions.

## J4 — Runbooks
Write operator runbooks:
- connector failure
- auth outage
- BigQuery cost spike
**Acceptance:** docs exist.

## J5 — Replay tool
CLI to replay raw partitions into canonical.
**Acceptance:** can rebuild a day without vendor calls.

## J6 — Security review checklist
Checklist for IAM, secrets, least privilege.
**Acceptance:** signed off before prod.

