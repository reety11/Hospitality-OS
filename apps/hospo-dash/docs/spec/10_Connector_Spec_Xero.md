# 10 — Connector Spec: Xero (Finance)

This connector ingests finance data for dashboards:
- bills due / overdue (AP)
- invoices (optional for revenue reconciliation)
- vendor spend
- bank transactions / balances (if available)

Implementation uses the official `xero-python` SDK:
- https://github.com/XeroAPI/xero-python.git

---

## 1) Credentials and configuration

### 1.1 Required credentials (Secret Manager)
- `XERO_CLIENT_ID`
- `XERO_CLIENT_SECRET`
- `XERO_REDIRECT_URI` (must match Xero app config)
- `XERO_SCOPES` (phase 1 default below)

### 1.2 Per-org connection state (Firestore)
For each org_id:
- `xero_tenant_id`
- `refresh_token` (encrypted at rest; stored in Secret Manager or Firestore with KMS envelope encryption)
- `access_token` (optional short-lived cache)
- `token_expires_at`
- `last_synced_at_utc`

---

## 2) OAuth flow (explicit)

### 2.1 Connect button (in Settings → Integrations)
User clicks “Connect Xero”.

We redirect to Xero consent screen with:
- client_id
- redirect_uri
- scopes
- state (CSRF token)
- response_type=code

### 2.2 Callback handling
On callback:
- exchange `code` for tokens (access + refresh)
- call Xero “connections” endpoint to get `tenant_id`
- store refresh token + tenant_id

### 2.3 Scopes (phase 1)
Minimum recommended:
- accounting.transactions
- accounting.contacts
- accounting.settings
- offline_access (for refresh token)

---

## 3) Data to fetch (phase 1)

### 3.1 Invoices / Bills
Use SDK AccountingApi:
- fetch invoices with:
  - types: ACCPAY (bills), optionally ACCREC
  - status: AUTHORISED, PAID (and maybe DRAFT if finance wants)
  - date range or If-Modified-Since incremental

Fields we need:
- invoice_id, invoice_number
- type, status
- contact id + name
- issue date, due date
- currency
- total, amount_due, amount_paid
- line items (for category spend where available)

### 3.2 Payments (optional but useful)
- payments for invoices (helps cash timing)

### 3.3 Accounts / Chart of accounts
- needed to group spend properly

### 3.4 Bank transactions / balances (optional)
If available in the connected tenant:
- bank transactions to estimate cash movement
- account balances (if Xero supports via endpoints and permissions)

---

## 4) Incremental sync algorithm

### 4.1 Cursor model
We store `last_synced_at_utc` per org.
We fetch:
- invoices modified since `last_synced_at_utc - 7 days` (overlap)
Same logic as other connectors.

### 4.2 Nightly schedule
- once per day (04:30 local)
- update canonical tables with MERGE

---

## 5) Data mapping rules (Xero → canonical)

### 5.1 Money
Xero returns decimal currency values. Convert to minor units:
- `minor = round(amount_major * currency_minor_unit)`

Store:
- currency_code
- currency_minor_unit
- total_minor, amount_due_minor, amount_paid_minor

### 5.2 Vendor spend
- Spend grouped by `contact_id` and by `account_code` where present.
- If invoice lines do not have account codes (common), we only show vendor-level totals.

---

## 6) Testing strategy

- OAuth flow test with Xero sandbox tenant
- ingestion test: load invoices and assert rows in `fact_finance_invoice`
- incremental test: update an invoice and confirm MERGE updates amount_due

