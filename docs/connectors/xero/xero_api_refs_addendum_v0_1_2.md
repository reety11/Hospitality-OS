# Hospo‑OS — Xero Connector Build Spec v0.1.2 (API References Addendum)
Date: 2026-02-01  
Status: **Addendum** to `xero_connector_build_spec_v0_1.md`  
Supersedes: `xero_connector_build_spec_v0_1_1_api_refs_addendum.md`

This addendum pins the **external Xero API facts** that the v0.1 connector must rely on (auth endpoints, tenant discovery, scopes, rate limits, allowed endpoints) to reduce implementation drift.

---

## 0) What this addendum does (and does not) cover
### Covers
- OAuth2 endpoints + token lifecycle constraints
- Tenant discovery / tenant selection
- Required scope set for v0.1 (read‑only finance)
- Rate limits + retry strategy assumptions
- Endpoint inventory the connector is allowed to call (v0.1)
- Explicit **“don’t rely on Journals endpoint”** for v0.1

### Does **not** cover
- Full field-by-field mapping for every Xero object (store raw payloads + map only what Hospo‑OS needs). Use Xero OpenAPI/SDK docs for full schemas.

---

## 1) OAuth2 (default mode) — endpoints + required behaviour
Hospo‑OS v0.1 uses **OAuth 2.0 Authorization Code flow (web)** by default.

### 1.1 Endpoints (pinned)
- Authorization: `https://login.xero.com/identity/connect/authorize`
- Token: `https://identity.xero.com/connect/token`

### 1.2 Token lifecycle constraints (must implement)
- Access tokens expire after **30 minutes**
- Refresh tokens rotate; when you refresh, you must replace the stored refresh token with the new one returned
- Unused refresh tokens expire after **60 days**
- If a refresh fails and you receive no response, you can retry using the existing refresh token for up to **30 minutes** grace

### 1.3 Storage requirements
- Store tokens per `connector_account_id`
- Encrypt at rest; store secrets in Secret Manager (or equivalent); never log token material
- Track `token_set_updated_at`, `last_refresh_at`

---

## 2) Tenant discovery (required for all Accounting API calls)
After OAuth connect, you must discover all tenants (orgs) that the user has authorised.

### 2.1 Connections endpoint (tenant discovery)
- `GET https://api.xero.com/connections`
- Header: `Authorization: Bearer <access_token>`

The response includes one or more connections containing `tenantId` (used as the Accounting API tenant identifier).

### 2.2 Tenant selection rule (v0.1)
- Default: If exactly 1 tenantId is present, use it.
- If multiple tenantIds:
  - Provider selects in **SuperAdmin** onboarding UI, OR
  - Default to the most recently updated connection (only if provider has not selected).

Store selected `tenantId` as `connector_account.external_account_id`.

---

## 3) Xero Developer pricing/policy constraints (pinned)
Important external constraints you must not ignore:
- Xero Developer pricing model changes effective **2 March 2026**
- Xero states that **data obtained from Xero’s APIs may not be used to train AI/ML models**
- Rate limits depend on tier; Starter shows **1000/day per org**, other tiers show **5000/day per org**
- “Journals endpoint” is listed as a premium feature requiring security assessment + use-case approval (Advanced tier)

**Hospo‑OS v0.1 stance (must implement):**
- Treat daily API budget as **1000 calls/day/org** (safe lower bound) unless tenant config overrides.
- Do **not** call the Journals endpoint in v0.1.
- All LLM use over Xero data is **inference-only** (summaries/extraction), never training/fine-tuning.

---

## 4) Scope set (v0.1)
### 4.1 Required scopes (recommended for v0.1)
- `openid profile email`
- `offline_access`
- `accounting.transactions` *(or the read-only equivalent if using granular scopes)*
- `accounting.settings`
- `accounting.contacts`
- `accounting.reports`

Notes:
- v0.1 is **read-only** with respect to Xero (no write-back).
- Do not request scopes you do not use.

### 4.2 Optional scopes (not required for v0.1)
- Files / attachments scopes if you later ingest Xero-hosted files via Files API
- Journals scope is **not** used in v0.1

---

## 5) Endpoint inventory (v0.1 allowlist)
The connector is allowed to call only these Xero Accounting API surfaces for v0.1.

### 5.1 Core accounting entities (read)
- **Invoices/Bills**: `/Invoices` (ACCPAY/ACCREC etc)
- **Contacts**: `/Contacts`
- **Accounts (chart)**: `/Accounts`
- **Tracking categories** (optional for site mapping): `/TrackingCategories`
- **Tax rates**: `/TaxRates` (optional)

### 5.2 Reports (read)
- Profit & Loss
- Trial Balance
- Bank Summary
- Budget Summary *(only if budgets are enabled)*

### 5.3 Header requirements (must enforce)
- For Accounting API calls: `xero-tenant-id: <tenantId>` header is required.

---

## 6) Incremental sync guidance (must implement)
Use:
- `If-Modified-Since` header (where supported) to reduce payloads
- Pagination to avoid over-fetching

---

## 7) Rate limits & retry (must implement)
Treat these as “hard physics” for a production connector:
- Per tenant/org: 60 calls/minute; daily cap varies by tier (see §3)
- On **429** responses:
  - Obey `Retry-After` header
  - Implement exponential backoff + jitter
- Limit concurrent calls; prefer sequential batching per tenant

---

## 8) “As of” timestamps (trust requirement)
Every financial metric output derived from Xero must carry:
- `data_as_of_ts` (UTC timestamp of newest source record included)
- `sync_completed_at` (when Hospo‑OS last finished a sync)

Expose in:
- dashboard tiles
- Telegram financial alerts (as a footer line)

---

## 9) Acceptance tests (must exist)
Using **Xero Demo Company**:
1. OAuth connect → token stored
2. Tenant discovery (`/connections`) returns tenantId → stored
3. At least one successful pull from each allowlisted endpoint group:
   - Invoices/Bills
   - Contacts
   - P&L + Trial Balance report
4. Incremental sync:
   - First run backfills N months
   - Second run uses If‑Modified‑Since (or equivalent) and pulls only deltas
5. Rate limit simulation:
   - Force a 429 path (mock) and verify Retry‑After handling
6. “As of” propagation:
   - Every output includes `data_as_of_ts`

---

## 10) Open questions (explicitly left for future versions)
- VAT position endpoint strategy (country dependent; likely report-driven)
- Whether to support Xero **Custom Connections** as an alternative auth mode (paid, simpler token handling)

