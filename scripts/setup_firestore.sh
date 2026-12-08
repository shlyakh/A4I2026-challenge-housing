#!/usr/bin/env bash
# Provision Google Cloud Firestore (Native Mode), TTL policies, composite indexes,
# and a least-privilege Cloud Run service account for the A4I2026 Housing Navigator backend.
# Safe to re-run (all operations are idempotent).
#
# Usage:
#   bash scripts/setup_firestore.sh [GCP_PROJECT_ID] [FIRESTORE_LOCATION] [DATABASE_ID] [SA_NAME]
# Example:
#   bash scripts/setup_firestore.sh my-a4i-project nam5 "(default)" housing-state-backend

set -euo pipefail

PROJECT_ID="${1:-${GOOGLE_CLOUD_PROJECT:-${GCP_PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}}}"
LOCATION="${2:-${FIRESTORE_LOCATION:-nam5}}"
DATABASE_ID="${3:-${FIRESTORE_DATABASE:-(default)}}"
SA_NAME="${4:-housing-state-backend}"

if [[ -z "${PROJECT_ID}" ]]; then
  echo "ERROR: Pass GCP_PROJECT_ID as arg 1 or run 'gcloud config set project <PROJECT_ID>'." >&2
  exit 1
fi

SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

echo "==> Project:         ${PROJECT_ID}"
echo "==> Location:        ${LOCATION}"
echo "==> Database:        ${DATABASE_ID}"
echo "==> Service Account: ${SA_EMAIL}"

echo "==> 1/5 Enabling required Google Cloud APIs..."
gcloud services enable \
  firestore.googleapis.com \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  --project="${PROJECT_ID}" --quiet

echo "==> 2/5 Ensuring Firestore Native database '${DATABASE_ID}' exists..."
if gcloud firestore databases describe --database="${DATABASE_ID}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  echo "    Database '${DATABASE_ID}' already exists."
else
  gcloud firestore databases create \
    --project="${PROJECT_ID}" \
    --database="${DATABASE_ID}" \
    --location="${LOCATION}" \
    --type=firestore-native \
    --quiet
fi

echo "==> 3/5 Ensuring composite indexes exist..."
gcloud firestore indexes composite create \
  --project="${PROJECT_ID}" \
  --database="${DATABASE_ID}" \
  --collection-group=tasks \
  --query-scope=COLLECTION_GROUP \
  --field-config=field-path=clinic_id,order=ascending \
  --field-config=field-path=status,order=ascending \
  --field-config=field-path=priority,order=ascending \
  --async \
  --quiet || echo "    (tasks COLLECTION_GROUP index already exists or is building.)"

echo "==> 4/5 Enabling Firestore native TTL policies (24h idempotency keys, 30d Tier 1 sessions)..."
gcloud firestore fields ttls update expires_at \
  --project="${PROJECT_ID}" \
  --database="${DATABASE_ID}" \
  --collection-group=idempotency \
  --enable-ttl \
  --async \
  --quiet || echo "    (idempotency TTL already enabled or updating.)"

gcloud firestore fields ttls update expires_at \
  --project="${PROJECT_ID}" \
  --database="${DATABASE_ID}" \
  --collection-group=sessions \
  --enable-ttl \
  --async \
  --quiet || echo "    (sessions TTL already enabled or updating.)"

echo "==> 5/5 Provisioning least-privilege service account '${SA_EMAIL}'..."
if ! gcloud iam service-accounts describe "${SA_EMAIL}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud iam service-accounts create "${SA_NAME}" \
    --project="${PROJECT_ID}" \
    --display-name="A4I Housing Navigator Session State Backend" \
    --quiet
fi

# Strictly least-privilege: Firestore R/W, BigQuery READ-ONLY (air-gapped), Vertex AI, Cloud Logging
for ROLE in \
  roles/datastore.user \
  roles/aiplatform.user \
  roles/bigquery.dataViewer \
  roles/bigquery.jobUser \
  roles/logging.logWriter; do
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${SA_EMAIL}" \
    --role="${ROLE}" \
    --condition=None \
    --quiet >/dev/null
  echo "    Bound ${ROLE}"
done

cat <<EOF

==> Firestore infrastructure setup complete!

Next steps:
1. Deploy Firestore security rules & indexes (optional if Frontend uses Firebase SDK):
     cd firestore && firebase deploy --only firestore:rules,firestore:indexes --project "${PROJECT_ID}"

2. Deploy the FastAPI backend to Cloud Run:
     bash scripts/deploy_backend.sh "${PROJECT_ID}" us-central1

3. When Agent Lane is ready, wire their agent in with ONE env var update on Cloud Run:
     gcloud run services update housing-state-backend \\
       --project="${PROJECT_ID}" --region=us-central1 \\
       --update-env-vars="ADK_AGENT_MODULE=housing_navigator.agent:root_agent"
EOF
