# Terraform (GCP Infra)

This folder contains the Terraform project for provisioning HospoDash on GCP.

## Prereqs
- Terraform installed (v1.x)
- A GCP project
- Authenticated gcloud / ADC (Application Default Credentials)

Example:
```bash
gcloud auth login
gcloud auth application-default login
```

## Configure variables
This Terraform project supports **dev** and **prod** via Terraform workspaces.

- Workspace `dev` uses state prefix `terraform/state/dev`
- Workspace `prod` uses state prefix `terraform/state/prod`

Create a `terraform.tfvars` file in this directory:

```hcl
project_id = "YOUR_GCP_PROJECT_ID"
region     = "europe-west2"
environment = "dev"

# Required for Cloud SQL private IP (US-005).
# This must be the VPC network self-link, e.g.:
# "projects/<PROJECT_ID>/global/networks/default"
vpc_network_self_link = "REPLACE_WITH_VPC_SELF_LINK"
```

## Remote state (GCS backend)
This project is configured to use a **GCS backend** for Terraform state (dev).

1) Create a bucket for Terraform state (one-time):

```bash
PROJECT_ID="YOUR_GCP_PROJECT_ID"
STATE_BUCKET="${PROJECT_ID}-tfstate"
REGION="europe-west2"

gcloud storage buckets create "gs://${STATE_BUCKET}" \
  --project "${PROJECT_ID}" \
  --location "${REGION}" \
  --uniform-bucket-level-access

# Optional but recommended: enable versioning
gcloud storage buckets update "gs://${STATE_BUCKET}" --versioning
```

2) Update the backend bucket placeholder in `main.tf`:

- Replace `REPLACE_WITH_STATE_BUCKET` with your state bucket name (e.g. `${PROJECT_ID}-tfstate`).

3) Re-init Terraform to migrate state:

```bash
terraform init -migrate-state
```

## Run Terraform (dev)
```bash
terraform init
terraform fmt
terraform validate

# Ensure you're in the dev workspace
terraform workspace list
terraform workspace new dev || terraform workspace select dev

terraform plan
terraform apply
```

## Run Terraform (prod)

1) Choose the prod workspace and plan:

```bash
terraform workspace new prod || terraform workspace select prod
terraform plan
```

2) Apply:

```bash
terraform apply
```

Notes:
- Keep `terraform.tfvars` environment-agnostic where possible.
- If you need different values for dev/prod (e.g. machine sizes), prefer using
  `-var-file=env/dev.tfvars` and `-var-file=env/prod.tfvars` (not committed), or
  wire explicit `*_dev`/`*_prod` variables only when necessary.

## Outputs
After `apply`, Terraform will print any configured outputs.

## Service accounts + IAM
Terraform also provisions **least-privilege service accounts** for core components:
- `hospo-api` — Cloud Run API (reads secrets, writes logs/metrics)
- `hospo-ingest` — ingestion jobs (BigQuery, GCS objects, Pub/Sub, logs/metrics)
- `hospo-deploy` — CI/CD deploy identity (push images + deploy Cloud Run)

You can see the created emails in the `service_accounts` output after `apply`.

## Artifact Registry
Terraform provisions two regional Artifact Registry Docker repositories in `var.region`:
- `hospo-backend` — backend container images
- `hospo-web` — web container images

## Cloud SQL (Postgres)
Terraform provisions a Cloud SQL Postgres instance with **private IP** (US-005):

- Instance name: `hospo-${environment}-pg`
- Database: `hospo_dash`
- User: `hospo_app`
- Password: generated and stored in Secret Manager (`cloudsql-${environment}-app-password`)

Notes:
- Private IP requires `vpc_network_self_link` to be set.
- In real environments you will also need private services access / VPC peering for Cloud SQL private IP.

## Serverless VPC Access connector (Cloud Run → Cloud SQL)
Terraform provisions a Serverless VPC Access connector in `var.region` (US-006).

Inputs:
- `vpc_network_self_link`: required (same network used for Cloud SQL private IP)
- `vpc_connector_cidr`: connector CIDR (default `10.8.0.0/28`)

## Cloud Run (placeholder API service)
Terraform defines a placeholder Cloud Run service for the API (US-011).

- Service name: `hospo-api-${environment}`
- Image: `var.api_image`
- Service account: `hospo-api`
- VPC connector: `google_vpc_access_connector.serverless` (egress private ranges only)

Env var placeholders:
- `DATABASE_URL`
- `DEV_JWT_SECRET`

Output:
- `cloud_run_services.api`

## Cloud Run (placeholder Web service)
Terraform defines a placeholder Cloud Run service for the web app (US-012).

## Cloud Run Job (ingestion)
Terraform defines a Cloud Run Job for ingestion (US-013).

- Job name: `hospo-ingest-${environment}`
- Image: `var.ingest_image`
- Service account: `hospo-ingest`
- VPC connector: `google_vpc_access_connector.serverless` (egress private ranges only)

Default args pattern (placeholders; can be overridden by the invoker):
- `--provider=$(PROVIDER)`
- `--start-date=$(START_DATE)`
- `--end-date=$(END_DATE)`

Env var placeholders:
- `DATABASE_URL`
- `PROVIDER`
- `START_DATE`
- `END_DATE`

Output:
- `cloud_run_jobs.ingest`

## Cloud Run Job (pubs pipeline)
Terraform defines a dedicated Cloud Run Job for the pubs end-to-end pipeline (US-09-002).

- Job name: `hospo-pubs-pipeline-${environment}`
- Image: `var.ingest_image`
- Entrypoint: `python -m ingest.pubs.jobs.run_pubs_pipeline`
- Service account: `hospo-ingest`

Required env vars wired by Terraform:
- `BQ_PROJECT` = `var.project_id`
- `BQ_DATASET` = `var.pubs_bq_dataset` (default `hospo_raw`)
- `BQ_LOCATION` = `var.bigquery_location`

Pubs-specific env overrides (optional):
- `PUBS_PIPELINE_STEPS` via `var.pubs_pipeline_steps`
- `LICENSING_SOURCES` via `var.pubs_licensing_sources`

Secrets:
- `COMPANIES_HOUSE_API_KEY` from Secret Manager secret `companies-house-api-key-${environment}`
- Optional `LLM_API_KEY` from an existing secret id via `var.pubs_llm_api_key_secret_id`

Manual run:
```bash
ENVIRONMENT="dev"
REGION="europe-west2"

gcloud run jobs execute "hospo-pubs-pipeline-${ENVIRONMENT}" \
  --region "${REGION}" \
  --wait
```

## Cloud Scheduler (ingestion cadence)
Terraform provisions Cloud Scheduler jobs that invoke the ingest Cloud Run Job (US-014).

- Sales refresh every 15 minutes (UTC): `hospo-${environment}-ingest-sales-15m`
- Reservations refresh every 15 minutes (UTC): `hospo-${environment}-ingest-reservations-15m`
- Nightly finance/backfill refresh at 02:00 UTC: `hospo-${environment}-ingest-nightly`

Notes:
- Scheduler calls the Cloud Run Jobs `:run` API over HTTPS and authenticates with an OAuth token from the `hospo-deploy` service account.
- Adjust schedules/time zone to match your local requirements.

Output:
- `cloud_scheduler_jobs`

## Cloud Scheduler (pubs pipeline cadence)
Terraform can provision a daily scheduler trigger for the pubs pipeline job (US-09-002).

- Job name: `hospo-${environment}-pubs-pipeline-daily`
- Default schedule: `0 3 * * *` (UTC)

Controls:
- Enable/disable schedule: `pubs_pipeline_schedule_enabled = true|false`
- Set cron: `pubs_pipeline_schedule = "0 3 * * *"`
- Set time zone: `pubs_pipeline_time_zone = "Etc/UTC"`

When disabled, Terraform removes only the scheduler job; the Cloud Run Job remains available for manual execution.

- Service name: `hospo-web-${environment}`
- Image: `var.web_image`
- Service account: `hospo-web`

Env var placeholders:
- `API_BASE_URL`

Output:
- `cloud_run_services.web`

## BigQuery datasets
Terraform provisions BigQuery datasets for the data platform (US-007):

- `hospo_raw`
- `hospo_staging`
- `hospo_marts`

Defaults:
- Table expiration is disabled (`default_table_expiration_ms = null`).
- Location defaults to `EU` via `var.bigquery_location`.

## GCS buckets
Terraform provisions GCS buckets for platform storage (US-008):

- Raw extracts bucket (versioning enabled): `${project_id}-hospo-${environment}-raw`
- dbt artifacts/logs bucket (optional but provisioned by default): `${project_id}-hospo-${environment}-dbt-artifacts`

Defaults:
- Buckets use **uniform bucket-level access**.
- Raw extracts bucket has **versioning enabled**.

## Pub/Sub topics
Terraform provisions Pub/Sub topics for ingestion triggers/events (US-009):

- `ingest-sales-${environment}`
- `ingest-reservations-${environment}`
- `ingest-finance-${environment}`

Output:
- `pubsub_topics`

## Monitoring (uptime + alert)
Terraform provisions basic monitoring (US-019):

- Uptime check: hits the API `/health` endpoint over HTTPS.
- Alert policy: fires when the uptime check fails and sends an email.

Configure the email address via:

```hcl
monitoring_alert_email = "ops@example.com"
```

## Secret Manager secrets
Terraform provisions Secret Manager secrets used by services (US-010):

- `dev-jwt-secret-${environment}`
- `xero-client-id-${environment}`
- `xero-client-secret-${environment}`
- `xero-redirect-uri-${environment}`
- `companies-house-api-key-${environment}`

Set a secret value by adding a new secret version:

```bash
PROJECT_ID="YOUR_GCP_PROJECT_ID"
ENVIRONMENT="dev"

echo -n "super-secret" | gcloud secrets versions add "dev-jwt-secret-${ENVIRONMENT}" \
  --project "${PROJECT_ID}" \
  --data-file=-

echo -n "YOUR_XERO_CLIENT_ID" | gcloud secrets versions add "xero-client-id-${ENVIRONMENT}" \
  --project "${PROJECT_ID}" \
  --data-file=-

echo -n "YOUR_XERO_CLIENT_SECRET" | gcloud secrets versions add "xero-client-secret-${ENVIRONMENT}" \
  --project "${PROJECT_ID}" \
  --data-file=-

echo -n "https://example.com/callback" | gcloud secrets versions add "xero-redirect-uri-${ENVIRONMENT}" \
  --project "${PROJECT_ID}" \
  --data-file=-

echo -n "YOUR_COMPANIES_HOUSE_API_KEY" | gcloud secrets versions add "companies-house-api-key-${ENVIRONMENT}" \
  --project "${PROJECT_ID}" \
  --data-file=-
```

Optional LLM secret wiring for pubs matching:
- Set `pubs_llm_api_key_secret_id = "<existing-secret-id>"` in `terraform.tfvars`.
- Set `pubs_llm_api_key_secret_version` if you do not want `latest`.

Output:
- `secrets`
