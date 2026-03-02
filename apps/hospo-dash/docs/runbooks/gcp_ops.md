# GCP Ops Runbook (Day-1)

This runbook is for operating HospoDash on Google Cloud.

It covers:
- applying infra (Terraform)
- deploying container images (Cloud Run)
- setting secrets (Secret Manager)
- viewing logs (Cloud Logging)
- rolling back (Cloud Run revisions)

## Prereqs

1) Install CLIs:

- `gcloud` (Google Cloud SDK)
- `terraform`

2) Authenticate and set your project:

```bash
gcloud auth login
gcloud auth application-default login

export PROJECT_ID="<gcp-project-id>"
export REGION="<region>"              # e.g. europe-west2
export ENVIRONMENT="<env>"            # e.g. dev

gcloud config set project "$PROJECT_ID"
```

Success looks like:
- `gcloud config get-value project` prints your `$PROJECT_ID`.

3) Ensure required GCP APIs are enabled (once per project):

```bash
gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  cloudbuild.googleapis.com \
  iam.googleapis.com \
  sqladmin.googleapis.com \
  vpcaccess.googleapis.com \
  cloudscheduler.googleapis.com \
  pubsub.googleapis.com \
  bigquery.googleapis.com
```

Success looks like:
- The command exits with status 0 and no "PERMISSION_DENIED".

## 1) Apply infrastructure (Terraform)

All Terraform lives under `infra/terraform`.

### 1.1 Initialize

```bash
cd infra/terraform

# If using remote state (recommended for dev), first create the state bucket (see README)
terraform init
```

Success looks like:
- Terraform prints `Terraform has been successfully initialized!`.

### 1.2 Plan

```bash
terraform plan \
  -var="project_id=$PROJECT_ID" \
  -var="region=$REGION" \
  -var="environment=$ENVIRONMENT" \
  -out tfplan
```

Success looks like:
- Terraform prints a summary like `Plan: X to add, Y to change, Z to destroy.`

### 1.3 Apply

```bash
terraform apply tfplan
```

Success looks like:
- Terraform prints `Apply complete!` and outputs are shown.

## 2) Deploy images to Cloud Run

This repo provisions Cloud Run services/jobs with image placeholders.

There are two common workflows:
- (A) Use Cloud Build to build & push images to Artifact Registry
- (B) Build locally, push to Artifact Registry

This runbook focuses on deployment (updating Cloud Run to point at a new image).

### 2.1 Identify service/job names

By convention, Terraform uses names like:
- API service: `hospo-api-$ENVIRONMENT`
- Web service: `hospo-web-$ENVIRONMENT`
- Ingest job: `hospo-ingest-$ENVIRONMENT`

You can list deployed services/jobs:

```bash
gcloud run services list --region "$REGION"
gcloud run jobs list --region "$REGION"
```

Success looks like:
- Your `hospo-*` resources appear in the output.

### 2.2 Deploy a new API image

```bash
export API_SERVICE="hospo-api-$ENVIRONMENT"
export API_IMAGE="<region>-docker.pkg.dev/$PROJECT_ID/<repo>/<image>:<tag>"

gcloud run deploy "$API_SERVICE" \
  --region "$REGION" \
  --image "$API_IMAGE" \
  --platform managed
```

Success looks like:
- `Service [hospo-api-...] revision [hospo-api-...-000..] has been deployed`
- The service URL is printed.

### 2.3 Deploy a new web image

```bash
export WEB_SERVICE="hospo-web-$ENVIRONMENT"
export WEB_IMAGE="<region>-docker.pkg.dev/$PROJECT_ID/<repo>/<image>:<tag>"

gcloud run deploy "$WEB_SERVICE" \
  --region "$REGION" \
  --image "$WEB_IMAGE" \
  --platform managed
```

Success looks like:
- A new revision is created and the service URL is printed.

### 2.4 Deploy a new ingest job image

```bash
export INGEST_JOB="hospo-ingest-$ENVIRONMENT"
export INGEST_IMAGE="<region>-docker.pkg.dev/$PROJECT_ID/<repo>/<image>:<tag>"

gcloud run jobs update "$INGEST_JOB" \
  --region "$REGION" \
  --image "$INGEST_IMAGE"
```

Success looks like:
- `Updated job [hospo-ingest-...]`.

## 3) Set secrets (Secret Manager)

Terraform creates certain secrets (example: Cloud SQL user password).

For app/runtime configuration, you will often add additional secrets.

### 3.1 Create a secret

```bash
export SECRET_NAME="HOSPO_SOME_SECRET"

printf '%s' '<secret-value>' | gcloud secrets create "$SECRET_NAME" \
  --replication-policy="automatic" \
  --data-file=-
```

If the secret already exists, add a new version:

```bash
printf '%s' '<secret-value>' | gcloud secrets versions add "$SECRET_NAME" --data-file=-
```

Success looks like:
- `Created version [...] of the secret [...]`.

### 3.2 Grant Cloud Run access to read a secret

Cloud Run runs as a service account. To allow it to read secrets:

```bash
export SERVICE_ACCOUNT_EMAIL="<service-account>@$PROJECT_ID.iam.gserviceaccount.com"

gcloud secrets add-iam-policy-binding "$SECRET_NAME" \
  --member "serviceAccount:$SERVICE_ACCOUNT_EMAIL" \
  --role "roles/secretmanager.secretAccessor"
```

Success looks like:
- `bindings:` includes `roles/secretmanager.secretAccessor` for your service account.

### 3.3 Verify secret access

```bash
gcloud secrets versions access latest --secret "$SECRET_NAME" > /dev/null
echo "OK"
```

Success looks like:
- Prints `OK` (and exits 0).

## 4) View Cloud Run logs

### 4.1 Tail logs for a service

```bash
gcloud run services logs tail "hospo-api-$ENVIRONMENT" --region "$REGION"
```

Success looks like:
- You see new log lines as requests happen.

### 4.2 Query logs (Cloud Logging)

```bash
gcloud logging read \
  "resource.type=cloud_run_revision AND resource.labels.service_name=hospo-api-$ENVIRONMENT" \
  --limit 50 \
  --format json
```

Success looks like:
- JSON log entries are returned (or an empty list if no traffic yet).

## 5) Roll back Cloud Run

Cloud Run creates a new revision per deploy. Rollback is done by routing traffic back to a previous revision.

### 5.1 List revisions

```bash
gcloud run revisions list \
  --service "hospo-api-$ENVIRONMENT" \
  --region "$REGION"
```

Success looks like:
- You see a list of revisions (most recent first).

### 5.2 Route 100% traffic to a previous revision

Pick a revision name from the list above:

```bash
export REVISION="<revision-name>"  # e.g. hospo-api-dev-00012-abc

gcloud run services update-traffic "hospo-api-$ENVIRONMENT" \
  --region "$REGION" \
  --to-revisions "$REVISION=100"
```

Success looks like:
- `Traffic updated` and the service continues serving.

### 5.3 Confirm the rollback

```bash
gcloud run services describe "hospo-api-$ENVIRONMENT" \
  --region "$REGION" \
  --format="value(status.traffic)"
```

Success looks like:
- The listed traffic targets include your chosen revision at `percent: 100`.

