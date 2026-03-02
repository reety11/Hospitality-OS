# Xero Connector Validation Plan (v0.1)

## Scope
Validate stories XC-001..XC-011 items 1–5: E2E runbook, BQ validation, GCS evidence, retry behavior, and idempotency.

## Steps
1) E2E run (OAuth already connected) — backfill then incremental.
2) BigQuery validation — dataset + table schemas + row counts + spot checks.
3) GCS evidence validation — raw JSON objects and attachment manifest when present.
4) Rate‑limit retry simulation — force 429 path and verify Retry‑After/backoff.
5) Idempotency — re‑run backfill + incremental and verify no duplicate rows.

## Outputs
- Console logs for backfill/incremental runs
- BQ query results (counts + sample rows)
- GCS listing
- Retry simulation output
- Idempotency verification
