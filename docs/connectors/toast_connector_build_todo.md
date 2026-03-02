# Toast Connector Build — TODO
Date: 2026-02-04

## Phase B (implementation)
- [x] Add Toast connector module scaffold under `hospo_os/connectors/toast/`.
- [x] Add Toast BQ tables (raw_toast_runs, raw_toast_checks_index, sales_by_daypart, labour_hours_daily).
- [x] Add Toast auth + API client + retry utilities.
- [x] Implement backfill + incremental services (ordersBulk, idempotent merges, raw GCS).
- [x] Add Toast connector endpoints to `hospo_os/app.py`.
- [x] Update core schemas for sales_daily + covers_daily to include Toast DDL fields.
- [x] Add Toast schemas under `infra/terraform/schemas/`.
- [x] Add Toast DDL doc under `docs/connectors/toast/`.
- [x] Update BQ connector contract tests to include Toast tables.
- [ ] Add minimal Toast fixture tests (optional, can be deferred).
- [ ] Validate with real Toast org when credentials available.

## Remaining questions (if needed)
- Confirm daypart labeling policy (service_windows order → lunch/dinner/other).
- Confirm refund/tips handling in v0.1 (currently NULL).
- Confirm whether to persist restaurant metadata back into site config.
