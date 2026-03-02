# 11 — GCP Setup Runbook (gcloud CLI)

This is a practical runbook you can hand to Codex to create the GCP foundation.

Assumptions:
- You have a GCP billing account.
- You want region close to the UK: **europe-west2 (London)**.
- You are OK starting with **one project for dev**. (Prod should be a separate project later.)

---

## 0) Set variables (edit these)

```bash
export PROJECT_ID="restaurant-analytics-dev-123"
export BILLING_ACCOUNT_ID="XXXXXX-XXXXXX-XXXXXX"
export REGION="europe-west2"
export ARTIFACT_REPO="containers"
export RAW_BUCKET="${PROJECT_ID}-raw-ingestion"
export APP_BUCKET="${PROJECT_ID}-app-assets"
```

---

## 1) Create project + link billing

```bash
gcloud projects create "$PROJECT_ID"
gcloud billing projects link "$PROJECT_ID" --billing-account="$BILLING_ACCOUNT_ID"
gcloud config set project "$PROJECT_ID"
```

Set default region:
```bash
gcloud config set run/region "$REGION"
gcloud config set functions/region "$REGION"
```

---

## 2) Enable required APIs

```bash
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  bigquery.googleapis.com \
  firestore.googleapis.com \
  pubsub.googleapis.com \
  cloudscheduler.googleapis.com \
  logging.googleapis.com \
  monitoring.googleapis.com \
  iam.googleapis.com \
  iamcredentials.googleapis.com
```

---

## 3) Create Artifact Registry (for Docker images)

```bash
gcloud artifacts repositories create "$ARTIFACT_REPO" \
  --repository-format=docker \
  --location="$REGION" \
  --description="Docker images for restaurant analytics platform"
```

Configure Docker auth:
```bash
gcloud auth configure-docker "${REGION}-docker.pkg.dev"
```

---

## 4) Create Cloud Storage buckets

Raw ingestion bucket (store vendor JSON):
```bash
gsutil mb -l "$REGION" "gs://${RAW_BUCKET}"
gsutil versioning set on "gs://${RAW_BUCKET}"
```

Optional: app assets bucket (exports, etc.)
```bash
gsutil mb -l "$REGION" "gs://${APP_BUCKET}"
gsutil versioning set on "gs://${APP_BUCKET}"
```

Lifecycle rule example (raw retention 13 months):
```bash
cat > lifecycle-raw.json <<'JSON'
{
  "rule": [
    {
      "action": {"type": "Delete"},
      "condition": {"age": 395}
    }
  ]
}
JSON

gsutil lifecycle set lifecycle-raw.json "gs://${RAW_BUCKET}"
```

---

## 5) Create BigQuery datasets

We create 4 datasets:
- raw
- staging
- canonical
- agg

```bash
bq --location=EU mk -d "${PROJECT_ID}:raw"
bq --location=EU mk -d "${PROJECT_ID}:staging"
bq --location=EU mk -d "${PROJECT_ID}:canonical"
bq --location=EU mk -d "${PROJECT_ID}:agg"
```

(Use location EU. BigQuery EU multi-region is fine for UK.)

---

## 6) Create Firestore (Native mode)

Firestore is used for:
- org/location metadata
- user memberships
- integration connection state (cursors)

```bash
gcloud firestore databases create \
  --location="$REGION" \
  --type=firestore-native
```

---

## 7) Create Pub/Sub topics

```bash
gcloud pubsub topics create ingestion.completed
gcloud pubsub topics create ingestion.failed
```

---

## 8) Create service accounts

```bash
gcloud iam service-accounts create api-metrics-sa --display-name "Metrics API service account"
gcloud iam service-accounts create connectors-sa --display-name "Connector runner service account"
gcloud iam service-accounts create transforms-sa --display-name "Warehouse transforms service account"
gcloud iam service-accounts create webapp-sa --display-name "Frontend webapp service account"
```

---

## 9) Grant IAM roles (principle of least privilege)

### 9.1 Metrics API SA permissions
```bash
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:api-metrics-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/bigquery.jobUser"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:api-metrics-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/bigquery.dataViewer"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:api-metrics-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/datastore.user"
```

### 9.2 Connectors SA permissions
```bash
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:connectors-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/storage.objectAdmin"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:connectors-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/bigquery.jobUser"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:connectors-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/bigquery.dataEditor"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:connectors-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:connectors-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/datastore.user"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:connectors-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/pubsub.publisher"
```

### 9.3 Transforms SA permissions
```bash
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:transforms-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/bigquery.jobUser"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:transforms-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/bigquery.dataEditor"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:transforms-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/storage.objectViewer"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:transforms-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/pubsub.subscriber"
```

---

## 10) Create secrets (placeholders)

Toast:
```bash
printf "TOAST_CLIENT_ID_VALUE" | gcloud secrets create toast_client_id --data-file=-
printf "TOAST_CLIENT_SECRET_VALUE" | gcloud secrets create toast_client_secret --data-file=-
printf "https://<toast-api-host>" | gcloud secrets create toast_api_base_url --data-file=-
```

OpenTable:
```bash
printf "OPENTABLE_CLIENT_ID_VALUE" | gcloud secrets create opentable_client_id --data-file=-
printf "OPENTABLE_CLIENT_SECRET_VALUE" | gcloud secrets create opentable_client_secret --data-file=-
printf "https://platform.opentable.com" | gcloud secrets create opentable_api_base_url --data-file=-
printf "https://platform.opentable.com" | gcloud secrets create opentable_oauth_url --data-file=-
```

Xero:
```bash
printf "XERO_CLIENT_ID_VALUE" | gcloud secrets create xero_client_id --data-file=-
printf "XERO_CLIENT_SECRET_VALUE" | gcloud secrets create xero_client_secret --data-file=-
printf "https://<your-domain>/xero/callback" | gcloud secrets create xero_redirect_uri --data-file=-
```

---

## 11) Cloud Scheduler jobs (stubs)

Create intraday job (every 15 minutes):
```bash
gcloud scheduler jobs create http intraday-sales-and-covers \
  --schedule="*/15 * * * *" \
  --uri="https://<CONNECTOR_RUNNER_URL>/run" \
  --http-method=POST \
  --message-body='{"run_type":"INTRADAY"}' \
  --time-zone="Europe/London"
```

Nightly job:
```bash
gcloud scheduler jobs create http nightly-refresh \
  --schedule="0 4 * * *" \
  --uri="https://<CONNECTOR_RUNNER_URL>/run" \
  --http-method=POST \
  --message-body='{"run_type":"NIGHTLY"}' \
  --time-zone="Europe/London"
```

(These URIs will be created once the connector runner Cloud Run service exists.)

---

## 12) Next steps after infra is up
- Deploy connector runner service + jobs
- Deploy transforms runner (Dataform/dbt)
- Deploy metrics API
- Deploy Next.js frontend

