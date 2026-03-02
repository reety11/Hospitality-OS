# PRD 01 — GCP Infrastructure & Deployment (Production-Ready Baseline)

## Objective
Provision a **repeatable** GCP environment for the Hospo Dash platform:
- BigQuery datasets + GCS buckets
- Cloud SQL Postgres
- Cloud Run services (api, web) + Cloud Run Job (ingest)
- Pub/Sub + Scheduler for refresh cadence
- Secret Manager for all credentials
- CI/CD workflows for build + deploy

## Constraints
- Must work **without** Toast/OpenTable credentials.
- Must be safe for a non-technical operator to run (clear runbook + least privilege).

## Key decisions
- Infra-as-code: Terraform (not click-ops).
- Deploy target: Cloud Run for everything server-side (no always-on servers).

## Refresh cadence (default)
- Sales + booked covers: every **15 minutes**
- Everything else: **nightly** (plus a small backfill window)

## User stories
See `prds_json/01_gcp_infra.prd.json`.
