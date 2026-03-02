# ADR 000 — Architecture defaults

## Status
Accepted

## Context
HospoDash V2 is being rebuilt as a clean monorepo. We want to capture the foundational technology choices so future work stays consistent.

## Decision
Default stack:

- Cloud: **GCP**
- Warehouse: **BigQuery**
- Compute: **Cloud Run**
- Primary DB: **Postgres**
- Frontend: **Next.js**
- Backend: **FastAPI**
- Transforms: **dbt**
- Secrets: **Secret Manager**

## Consequences
- New services should target Cloud Run and use Postgres for operational state.
- Analytics models should land in BigQuery and be built via dbt.
- Secrets should be sourced from Secret Manager (local dev can use env vars).
