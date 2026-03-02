# Xero Connector Acceptance Tests (v0.1.0)
Date: 2026-02-02

## Must pass
1) OAuth connect succeeds; tokens stored in Secret Manager; refresh rotation works.
2) /connections tenant discovery returns tenantId; stored and used as xero-tenant-id.
3) Backfill writes raw payloads to GCS and populates:
   - raw_xero_contacts_index
   - raw_xero_bills_index
   - raw_xero_ledger_snapshots_index
   - xero_bills and xero_bill_lines
   - bank_balance_snapshots
4) Re-running backfill is idempotent (no duplicates).
5) Incremental sync runs twice without duplication.
6) Any 429 path obeys Retry-After + backoff.
7) Any downstream metric derived from Xero shows “Data updated as of …”.
