# PRD 00 — Foundation: Repo, Contracts, Dev Environment

## Objective
Create a production-grade repo foundation that future agents can build on without drifting:
- One monorepo layout
- Repeatable local dev
- Automated quality gates (lint, typecheck, tests)
- A written “contract” layer (what must not drift)
- A minimal API + web shell that compiles and runs

## Explicit decisions (defaults)
These are **defaults** unless a later PRD explicitly changes them:
- Cloud: **GCP**
- Warehouse: **BigQuery**
- Object storage: **GCS**
- Compute: **Cloud Run (services + jobs)**
- App database: **Postgres (Cloud SQL in prod, docker-compose locally)**
- Backend: **FastAPI (Python 3.11)**
- Frontend: **Next.js (TypeScript)**
- Transforms: **dbt (BigQuery)**
- Secrets: **Secret Manager**
- CI: **GitHub Actions**
- Auth (dev): **JWT “dev mode”** (prod IdP integrated in a later PRD)

## Out of scope
- Real vendor credentials (Toast / OpenTable)
- Production IdP setup (Firebase/Auth0) beyond a dev-safe JWT mode

## Deliverables
- Repo skeleton with docs, Makefile, and CI
- API service scaffold with tests and Dockerfile
- Web app scaffold with lint/typecheck and Dockerfile
- DB migrations scaffold + initial tables for multi-tenancy and integrations
- Agent guidance files (AGENTS.md + contracts doc + ralph scaffolding)

## User stories
See `prds_json/00_foundation.prd.json`.
