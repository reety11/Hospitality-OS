# 05 — Performance, Reliability, Security, Observability

This document defines how we keep the system fast, safe, and maintainable in production.

---

## 1) Authentication and authorisation (explicit)

### 1.1 Authentication (who are you?)
**Decision:** Firebase Authentication (email+password) for phase 1.

Why:
- fast to implement
- secure by default
- integrates well with GCP

Phase 1 login methods:
- Email + password
- Password reset emails

### 1.2 Authorisation (what can you see/do?)
We implement **RBAC** with roles:
- OWNER (org-wide access)
- GM (location-level access)
- OPS_MANAGER (multi-location)
- FINANCE (finance pages)
- VIEWER (read-only)

Authorisation source of truth:
- Firestore collection `org_memberships`
  - user_id
  - org_id
  - role
  - allowed_location_ids (optional; if empty, all in org)

API rule (must be enforced on every request):
- Resolve user_id from JWT
- Load memberships
- Reject if no membership
- For location-scoped endpoints: require location_id ∈ allowed_location_ids

---

## 2) Tenant isolation (defence in depth)

### 2.1 Application-level (primary)
- API never accepts org_id from the client as “truth”.
- API derives org_id from user membership.
- Every BigQuery query includes `WHERE org_id = @org_id`.

### 2.2 Warehouse-level (secondary)
**Decision:** BigQuery Row-Level Security policies on canonical+agg tables.

- Policy: only service account `api-metrics-sa` can query tables
- (end-users do not have BigQuery access)

Optional (later):
- authorised views per org (if we need to delegate access)

### 2.3 Storage-level (raw)
- Raw bucket uses object prefixes per org/location
- Only connector service accounts can write those prefixes
- Only transform SA can read those prefixes

---

## 3) Secrets management

**Decision:** GCP Secret Manager for all secrets.

Secrets to store:
- Toast client_id / client_secret
- OpenTable client_id / client_secret (Basic auth)
- Xero client_id / client_secret + refresh tokens
- Webhook secrets (if enabled)

Rules:
- Secrets never appear in logs.
- Secrets are injected into Cloud Run via environment variables at deploy-time, or fetched at runtime via Secret Manager API.
- Per-org secrets are stored as separate secret versions with strict IAM.

---

## 4) GDPR and privacy (practical approach)

### 4.1 Data minimisation (default)
We do not need diner PII for dashboards.

**Decision:** store only:
- reservation_id
- guest_id (opaque)
- party_size
- timestamps
- state
- pos spend fields

We do NOT store:
- guest name
- email
- phone
- free-text notes (guest_request, venue_notes) in phase 1

If a customer explicitly wants these for ops workflows, that becomes a separate scope item (and increases GDPR obligations).

### 4.2 Retention policy (default)
- RAW GCS: 13 months
- BigQuery canonical/agg: 25 months
Reason: supports YoY comparisons.

### 4.3 Right to erasure
Because we do not store PII in phase 1, “forget me” requests are low-impact.
If we add PII later, we implement:
- diner record deletion by guest_id across tables
- audit log of deletion request

---

## 5) Performance targets (explicit)

### 5.1 Dashboard API target
- P50 API latency: < 300ms
- P95 API latency: < 800ms

Assumptions:
- aggregate tables used (small scans)
- caching enabled for common queries

### 5.2 BigQuery query design requirements
- all fact/agg tables partitioned by date
- cluster by `org_id`, `location_id`
- queries must always filter date range + org_id

---

## 6) Reliability strategy

### 6.1 SLIs / SLOs (phase 1)
- API availability: 99.5% monthly
- Data freshness:
  - intraday sales: updated within 20 minutes 95% of time
  - nightly refresh: completed by 06:00 local 95% of days

### 6.2 Connector retries
- 5 retries with exponential backoff
- classify errors:
  - 4xx auth: fail fast, alert “reconnect required”
  - 429 rate limit: backoff and retry
  - 5xx: retry

### 6.3 Dead letter strategy
- On repeated failure, publish message to `ingestion.failed`
- Alert includes:
  - org_id
  - connector
  - location_id
  - error class + message
  - last successful sync time

---

## 7) Observability (logging, monitoring, alerting)

### 7.1 Structured logging (required)
All services log JSON with fields:
- service
- env
- request_id / run_id
- org_id (where applicable)
- location_id (where applicable)
- connector
- severity
- event_name
- latency_ms
- error_code / error_message

### 7.2 Monitoring dashboards (minimum)
- API:
  - request rate
  - latency p50/p95
  - error rate
- Connectors:
  - runs succeeded/failed per day
  - lag since last successful sync
- BigQuery:
  - bytes processed per day (cost proxy)
  - query latency

### 7.3 Alert policies (minimum)
- API error rate > 2% for 10 minutes
- connector job failures > 3 consecutive runs for any org
- data freshness breach (sales not updated in >45 minutes during service hours)

---

## 8) Backups and disaster recovery

### 8.1 BigQuery
BigQuery is highly durable; we still implement:
- daily snapshot tables (optional) for critical aggregates
- export critical config from Firestore (org memberships, integration metadata) nightly to GCS

### 8.2 GCS raw
- versioning enabled
- lifecycle rules enforce retention and storage class transitions

---

## 9) Audit trail (operational trust)

We maintain an `audit_events` table:
- timestamp
- user_id (if user action)
- org_id
- action (CONNECT_INTEGRATION / DISCONNECT / VIEW_EXPORT / etc.)
- metadata JSON

