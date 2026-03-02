# Xero Connector Validation TODO

- [x] Run backfill + incremental (E2E)
- [x] BQ validate: dataset location EU, tables exist, counts + samples
- [x] GCS validate: raw payload objects exist; attachments manifest if present
- [x] Retry/429 simulation via call_with_retry
- [x] Idempotency: re‑run backfill + incremental; confirm no duplicates
