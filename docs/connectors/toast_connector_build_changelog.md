# Toast Connector Build — Changelog
Date: 2026-02-04

## Implemented
- Added `hospo_os/connectors/toast/` module: auth, client, retry, backfill, incremental, runner.
- Added Toast BQ tables (raw_toast_runs, raw_toast_checks_index, sales_by_daypart, labour_hours_daily).
- Added Toast endpoints in `hospo_os/app.py`:
  - `/connectors/toast/connect`
  - `/connectors/toast/bq/apply`
  - `/connectors/toast/backfill`
  - `/connectors/toast/incremental`
- Expanded core `sales_daily` + `covers_daily` schemas to include Toast DDL fields.
- Added Toast schema JSON files under `infra/terraform/schemas/`.
- Added Toast DDL doc in `docs/connectors/toast/`.
- Updated connector BQ contract tests to include Toast tables.

## Deferred / pending
- Real org testing (requires credentials).
- Optional fixture-based tests.
