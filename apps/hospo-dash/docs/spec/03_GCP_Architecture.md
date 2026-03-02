# 03 — System Architecture on GCP (End-to-End)

This is the end-to-end architecture for a production-grade, multi-tenant dashboard platform on **GCP**.

---

## 1) Why GCP + BigQuery (plain English)

### 1.1 The core workload is “read dashboards from pre-aggregated tables”
For this product:
- most data updates **nightly**
- only sales + booked covers update **every ~15 minutes**
- datasets per restaurant are small (compared to “big data”)

That maps very well to **BigQuery**:
- storage is cheap
- compute is pay-per-query
- there is no “always-on warehouse” running when nobody is looking

### 1.2 Snowflake vs BigQuery (explicit trade-off)
Snowflake is excellent, but in early-stage analytics SaaS it often feels “always on” because:
- people allocate a warehouse size
- people keep it running for interactive performance
- people end up paying for idle capacity if not careful

With BigQuery we can:
- use partitioned tables so most queries scan tiny data
- pre-aggregate into small tables for dashboards
- keep Cloud Run services scaling to zero

**Decision:** Phase 1 uses **BigQuery** on-demand (no reserved slots).
We revisit reserved capacity only when we have high, predictable query volume (hundreds/thousands of sites).

---

## 2) High-level architecture diagram (described in words)

### 2.1 Ingestion path
1. **Cloud Scheduler** triggers connector jobs on a schedule:
   - every 15 min: Toast sales + OpenTable reservations (today)
   - nightly: full refresh jobs (last 7 days backfill, Xero)
2. Scheduler calls **Cloud Run Jobs** (preferred) or Cloud Run service endpoints.
3. Each connector job:
   - pulls data from vendor APIs
   - writes raw JSON to **GCS Raw Bucket**
   - loads/merges data into **BigQuery RAW tables**
   - emits a “load complete” event to **Pub/Sub** (topic per domain)

### 2.2 Processing / transformation path
4. Pub/Sub triggers a **Dataform** (or dbt) run:
   - RAW → STAGING (typed)
   - STAGING → CANONICAL (vendor-agnostic)
   - CANONICAL → AGGREGATES (dashboard tables)
5. Aggregates are updated incrementally:
   - intraday: only today’s partitions
   - nightly: last 7 days (configurable) + any restatements

### 2.3 Serving path (API + frontend)
6. **Next.js frontend** (Cloud Run) calls the **Metrics API** (FastAPI on Cloud Run).
7. Metrics API:
   - verifies auth (JWT)
   - checks org/location membership + role permissions
   - reads aggregate tables from BigQuery
   - caches responses (Redis + CDN caching)
8. Frontend renders dashboards with:
   - skeleton loading
   - progressive chart rendering
   - cached data for recent ranges

---

## 3) GCP components (explicit list)

### 3.1 Compute
- **Cloud Run (service)**: `api-metrics`
- **Cloud Run (service)**: `web-dashboard` (Next.js)
- **Cloud Run Jobs**: `job-connector-toast`, `job-connector-opentable`, `job-connector-xero`
- Optional later:
  - Dataflow for heavy transforms (not needed in phase 1)

### 3.2 Storage
- **GCS bucket**: `raw-ingestion` (raw JSON, partitioned by vendor/org/location/date)
- **BigQuery**:
  - dataset `raw` (raw tables)
  - dataset `staging`
  - dataset `canonical`
  - dataset `agg`

### 3.3 Orchestration and messaging
- **Cloud Scheduler**: cron triggers for jobs
- **Pub/Sub**:
  - topic `ingestion.completed`
  - topic `ingestion.failed` (dead letter or alert)

### 3.4 Auth and tenant metadata
- **Firebase Authentication (or Identity Platform)** for user auth
- **Firestore** for:
  - orgs
  - locations
  - user memberships + roles
  - integration connection metadata (what is connected, last sync)

### 3.5 Security and secrets
- **Secret Manager** for:
  - vendor credentials
  - encryption keys (if needed)
  - webhook secrets
- **IAM** with per-service accounts

### 3.6 Observability
- Cloud Logging
- Cloud Monitoring + Alerting
- Error Reporting
- Trace (optional)
- Optional: Sentry for frontend

---

## 4) Multi-tenant isolation model (explicit)

### 4.1 Logical model (default)
- One BigQuery project per environment (dev/staging/prod)
- Shared datasets across tenants
- Every fact/agg table contains `org_id` and `location_id`
- API always queries with mandatory filters on org_id and (optionally) location_id

### 4.2 Enforced isolation (defence in depth)
We enforce isolation in **three layers**:

1) **Application layer (primary)**
- API resolves current user → org memberships → allowed location_ids
- API injects tenant filters into every query.

2) **Warehouse layer (secondary)**
- Use BigQuery **Row Level Security** policies that restrict rows by `org_id`.
- API service account is the only principal allowed to query tables.
- (Users never query BigQuery directly.)

3) **Storage layer (raw data)**
- Raw data stored with org/location prefix paths.
- Only connector service accounts can write; only transform service can read.

### 4.3 Optional high-isolation mode (future)
For large customers or high-risk environments:
- dedicate a BigQuery dataset per org, OR
- dedicate an entire GCP project per org

This is not needed for phase 1, but the architecture allows it.

---

## 5) Scaling strategy (10 → 1,000 → 10,000 customers)

### 5.1 At 10 customers
- BigQuery on-demand
- Cloud Run scales to zero most of the day
- Minimal caching needed

### 5.2 At 1,000 customers
Key changes:
- move intraday refresh to batched incremental loads per tenant
- add Redis caching for common queries
- consider BigQuery clustering and aggregate table optimisation
- tighten partition pruning and query design

### 5.3 At 10,000 customers
Key changes:
- move to dedicated ingestion queue per connector (Cloud Tasks)
- reserved BigQuery slots for predictable performance
- split BigQuery datasets by region if needed
- optional tenant sharding by project for the biggest customers

---

## 6) Environments (must exist)

- `dev` — single shared environment; test tenant(s)
- `staging` — production-like; used for release validation
- `prod` — real customers

Rule: no production credentials in dev.

