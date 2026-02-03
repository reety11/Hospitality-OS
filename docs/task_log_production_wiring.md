# Production Wiring Task Log

## 2026-02-02
- Added Postgres client + JSON serialization helpers for persistent stores.
- Added Google Cloud Storage client and Telegram API client implementations.
- Implemented Postgres-backed stores for Action Hub, Onboarding, Cadence, Org Memory, and logs.
- Wired `hospo_os/app.py` to select Postgres + real Telegram/GCS based on env flags.
- Added dependencies: `psycopg[binary]`, `psycopg_pool`, `google-cloud-storage`, `httpx`.

## Remaining
- Configure Cloud Run env vars to enable Postgres + real Telegram/GCS.
- Ensure service account has permission to sign GCS URLs if required.
- Validate Telegram + DB end-to-end with live webhook.
