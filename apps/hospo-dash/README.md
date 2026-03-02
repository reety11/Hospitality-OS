# HospoDash V2 (Clean Repo)

Clean rebuild of HospoDash V2 using the Ralph loop pattern.

## Repo layout

This monorepo is organized by product surface and service:

- `apps/web/` — Next.js web app (shell)
- `services/api/` — FastAPI API service (shell)
- `services/ingest/` — ingestion workers/services (shell)
- `analytics/dbt/` — dbt project for transforms (shell)
- `infra/terraform/` — Terraform infrastructure (shell)
- `docs/` — specs and contracts
- `scripts/` — automation, including Ralph loop runner

Most folders start as scaffolds and will be filled in by PRD stories.

## Development

- Primary quality gate: `make check`
- (When present) local dev: `make dev-api`, `make dev-web`

## Operational API contracts

Hospo-dash must treat Hospo-OS as the operational source of truth.

- Hospo-OS Operational API (Action Hub + Shift Reports): `../../docs/contracts/hospo_os_operational_api.latest.md`

## dbt (analytics)

The dbt project lives in `analytics/dbt`.

To run locally:

1) Install dbt dependencies (included in `requirements-dev.txt`):

   - `python3 -m pip install -r requirements-dev.txt`

2) Export environment variables:

   - `export GCP_PROJECT=...`
   - `export BQ_DATASET=...`
   - `export GOOGLE_APPLICATION_CREDENTIALS=/path/to/service-account.json`
   - Optional: `export BQ_LOCATION=US`

3) Run dbt from within the project:

   - `cd analytics/dbt && dbt debug --profiles-dir .`
   - `cd analytics/dbt && dbt run --profiles-dir .`
