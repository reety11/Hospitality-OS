# Xero Connector Validation Changelog

## 2026-02-04
- Initialized validation plan + todo.
- E2E backfill + incremental succeeded (JD_demo).
- BigQuery inserts fixed by coercing TIMESTAMP/DATE types for MERGE params.
- Dataset creation now enforced with location (EU).
- bank_balance_snapshots table created; no rows because demo Bank Summary returned 0.
- xero_bill_lines row count 0 because demo invoices have empty line_items.
- Attachments path empty (demo org has no attachments).
- Retry simulation confirmed Retry-After respected.
- Idempotency confirmed: counts stable after re-run.
