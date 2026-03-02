# 04 — Data Pipelines and Refresh Strategy (Phase 1)

This document defines **exactly how data moves**, how often, and how we handle change and failure.

---

## 1) Freshness requirements (explicit)

### 1.1 “Near real-time” (every 15 minutes)
Only:
- **Sales** (Toast)
- **Booked/Seated covers** (OpenTable)

### 1.2 Nightly (once per day)
Everything else:
- Labour (Toast labour endpoints)
- Finance (Xero)
- Menu metadata (Toast menus)

### 1.3 Restatement window (late edits)
We re-sync a backwards-looking window to catch “fixes” made after the day ends.

**Decision:** nightly re-sync last **7 days** for Toast orders and OpenTable reservations.

This is cheap (small data) and avoids missing corrections.

---

## 2) Ingestion pattern (must be the same for every connector)

Each connector must implement the following lifecycle:

1. **Acquire credentials** (from Secret Manager)
2. **Fetch data** from vendor API with an incremental cursor
3. **Persist raw payload** to GCS (immutable)
4. **Load into BigQuery RAW** (append-only)
5. **Upsert into STAGING/CANONICAL** (MERGE)
6. **Emit ingestion event** (Pub/Sub) to trigger aggregates
7. **Update cursor + job status** (Firestore)

---

## 3) Job orchestration on GCP (explicit)

### 3.1 Scheduler → Cloud Run Jobs
- Cloud Scheduler triggers Cloud Run Job execution with payload:
  - org_id
  - location_id (optional, can be “ALL”)
  - connector name
  - run_type: INTRADAY | NIGHTLY | BACKFILL
  - run_id (UUID)

### 3.2 Concurrency control
We must not overload vendor APIs.

**Decision:** use Cloud Tasks (phase 1 optional, recommended) OR limit concurrency inside the job.

Default approach:
- One job invocation per org per connector.
- Inside the job:
  - process locations sequentially
  - if org has >10 locations: parallelise with max concurrency=3.

---

## 4) Connector-specific schedules (phase 1)

### 4.1 Toast (POS)
**Intraday schedule**
- every 15 minutes
- window: last_cursor_time - 30 minutes → now (overlap catches missed events)
- endpoint: `GET /ordersBulk`

**Nightly schedule**
- daily at 04:00 local time
- window: now - 7 days → now

### 4.2 OpenTable (Reservations)
**Intraday schedule**
- every 15 minutes
- window: `updated_after = last_cursor_time - 30 minutes`
- also constrain by scheduled_time range:
  - scheduled_time_from = start of today (local)
  - scheduled_time_to = end of today + 1 day (local) (captures late bookings)

**Nightly schedule**
- daily at 04:10 local time
- window: now - 7 days → now
- includes reservations scheduled in that range (and any updates)

### 4.3 Xero (Finance)
**Nightly schedule**
- daily at 04:30 local time
- window: `if_modified_since = last_cursor_time - 7 days`
- fetch:
  - bills (ACCPAY)
  - sales invoices (ACCREC) (optional for dashboards)
  - payments
  - accounts
  - bank balances (if enabled)

(We do not need intraday finance refresh in phase 1.)

---

## 5) Raw data storage (GCS) — path conventions

Bucket: `gs://<project>-raw-ingestion`

Path format (must be followed):
- `vendor=<vendor>/org_id=<org_id>/location_id=<location_id>/date=<YYYY-MM-DD>/run_id=<run_id>/<resource>_<timestamp>.json`

Example:
- `vendor=toast/org_id=abc/location_id=loc1/date=2026-02-06/run_id=.../orders_20260206T120000Z.json`

Raw files must include metadata fields in the JSON envelope:
- vendor
- org_id
- location_id
- pulled_at_utc
- cursor_start
- cursor_end
- request_url (redact tokens)
- response_body (payload)

Reason: replay/debug without re-calling vendors.

---

## 6) BigQuery RAW tables (append-only)

We create one raw table per resource, schema:

- org_id STRING
- location_id STRING
- vendor STRING
- resource STRING (orders/reservations/invoices/…)
- pulled_at_utc TIMESTAMP
- cursor_start_utc TIMESTAMP (nullable)
- cursor_end_utc TIMESTAMP (nullable)
- raw_payload JSON (BigQuery JSON type)
- raw_gcs_uri STRING

Partition: `DATE(pulled_at_utc)`

RAW tables are append-only, no deletes.

---

## 7) Upserts and deduplication (canonical correctness)

### 7.1 Idempotency rule
Vendor IDs are unique keys. We always MERGE on those keys.

### 7.2 Dedup strategy
Because we use overlapping windows, we will fetch the same objects multiple times.

We resolve this by:
- in STAGING: keep the latest record per vendor ID by `vendor_last_modified_at` (or `updated_at_utc`)
- in CANONICAL: MERGE based on vendor ID and update if the incoming record is newer

---

## 8) Schema drift (vendor fields change)

### 8.1 Strategy
- RAW stores full JSON (no loss).
- STAGING uses tolerant parsing:
  - BigQuery `SAFE_CAST`
  - null defaults where fields missing

### 8.2 Adding new fields
When we need new fields:
- add columns to STAGING/CANONICAL tables (nullable)
- backfill last 30 days (cheap) to populate

---

## 9) Aggregate refresh strategy (dashboard performance)

### 9.1 Why aggregates
Dashboards must be fast and predictable. We avoid querying billions of raw rows.

**Decision:** dashboards query only `agg_*` tables.

### 9.2 Incremental aggregate updates
- Intraday aggregate refresh only touches:
  - today’s partition of `agg_sales_intraday_15m`
  - today’s partition of `agg_reservations_intraday_15m`
- Nightly rebuild refreshes:
  - last 7 days of `agg_sales_daily`
  - last 7 days of reservation aggregates
  - top items period tables

Implementation:
- Use Dataform incremental tables or scheduled MERGE statements.

---

## 10) Failure modes + recovery

### 10.1 Vendor API failure
- Retry with exponential backoff (max 5 retries)
- If still failing:
  - mark job FAILED
  - send Pub/Sub message to `ingestion.failed`
  - create alert in Monitoring

### 10.2 Partial failure (some locations fail)
- Store per-location status
- Continue other locations
- Surface warning in admin UI: “2/10 locations failed to sync”

### 10.3 Replay
Because RAW is stored, we can replay a day by:
- re-running STAGING/CANONICAL transforms from raw JSON for that date partition
- (no vendor calls needed)

