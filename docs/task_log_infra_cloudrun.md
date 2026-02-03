# Infra Log — Cloud Run + Cloud SQL

## Scope
Provision GCP infrastructure needed for production deployment (Cloud SQL Postgres, VPC, VPC connector, Cloud Run service).

## Tasks
- [x] Create VPC + subnet + PSA range for private Cloud SQL
- [x] Create Cloud SQL Postgres instance + database + app user
- [x] Store DB password in Secret Manager
- [x] Create Telegram bot secrets in Secret Manager
- [x] Create Serverless VPC Connector
- [x] Grant IAM roles for Cloud Build + Secret Manager
- [x] Deploy Cloud Run service
- [x] Create GCS buckets for raw + attachments
- [x] Grant GCS object permissions for Cloud Run service account
- [x] Configure Cloud Run env + secrets for Postgres/GCS/Telegram

## Progress
- 2026-02-02: VPC `hospo-os-vpc`, subnet `hospo-os-subnet`, PSA `hospo-os-psa` created.
- 2026-02-02: Cloud SQL instance `hospo-os-postgres`, DB `hospo_os`, user `hospo_app` created.
- 2026-02-02: Secrets created: `hospo-postgres-password`, `hospo-telegram-bot-token`, `hospo-telegram-webhook-secret`.
- 2026-02-02: VPC connector `hospo-os-connector` created (region europe-west2).
- 2026-02-02: IAM updated: secret access for compute SA; run.admin + serviceAccountUser for Cloud Build SA.
- 2026-02-02: Cloud Run deploy failed (container didn’t start) — added uvicorn/gunicorn to dependencies.
- 2026-02-02: Added Dockerfile to ensure uvicorn is available at runtime for Cloud Run.
- 2026-02-02: Cloud Run deployed: `hospo-os-api` (URL: https://hospo-os-api-492325753200.europe-west2.run.app).
- 2026-02-02: Telegram webhook set for tenant_id=jd_demo site_id=town_demo (router endpoint).
- 2026-02-02: GCS buckets created: `hospo-os-attachments`, `hospo-os-raw-492325753200`.
- 2026-02-02: Cloud Run service account granted GCS objectAdmin on both buckets.
- 2026-02-02: Cloud Run service account granted `roles/iam.serviceAccountTokenCreator` for signed URLs.
- 2026-02-02: Cloud Run env updated with Postgres/GCS/Telegram settings + secrets.
