#!/usr/bin/env bash
# Build and deploy the Firestore Session State & ADK Gateway backend to Cloud Run.
#
# Usage:
#   bash scripts/deploy_backend.sh [GCP_PROJECT_ID] [REGION] [SERVICE_NAME] [ADK_AGENT_MODULE]
# Example (standalone coordination backend before agent wire-in):
#   bash scripts/deploy_backend.sh my-a4i-project us-central1
# Example (with teammate ADK agent wired in):
#   bash scripts/deploy_backend.sh my-a4i-project us-central1 housing-state-backend housing_navigator.agent:root_agent

set -euo pipefail

PROJECT_ID="${1:-${GOOGLE_CLOUD_PROJECT:-${GCP_PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}}}"
REGION="${2:-${GCP_REGION:-us-central1}}"
SERVICE_NAME="${3:-housing-state-backend}"
AGENT_MODULE="${4:-${ADK_AGENT_MODULE:-}}"
SA_NAME="${SA_NAME:-housing-state-backend}"
DATABASE_ID="${FIRESTORE_DATABASE:-(default)}"
REPO_NAME="${AR_REPO:-a4i-housing}"

if [[ -z "${PROJECT_ID}" ]]; then
  echo "ERROR: Pass GCP_PROJECT_ID as arg 1 or run 'gcloud config set project <PROJECT_ID>'." >&2
  exit 1
fi

SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/${SERVICE_NAME}:latest"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo "==> Ensuring Artifact Registry repo '${REPO_NAME}' exists in '${REGION}'..."
if ! gcloud artifacts repositories describe "${REPO_NAME}" --location="${REGION}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud artifacts repositories create "${REPO_NAME}" \
    --project="${PROJECT_ID}" \
    --location="${REGION}" \
    --repository-format=docker \
    --quiet
fi

echo "==> Building container image via Cloud Build using firestore/Dockerfile..."
BUILD_CONFIG="$(mktemp)"
trap 'rm -f "${BUILD_CONFIG}"' EXIT
cat > "${BUILD_CONFIG}" <<YAML
steps:
  - name: 'gcr.io/cloud-builders/docker'
    args: ['build', '-f', 'firestore/Dockerfile', '-t', '${IMAGE_URI}', '.']
images:
  - '${IMAGE_URI}'
YAML

gcloud builds submit "${REPO_ROOT}" \
  --project="${PROJECT_ID}" \
  --config="${BUILD_CONFIG}" \
  --quiet

echo "==> Deploying '${SERVICE_NAME}' to Cloud Run (min-instances=1, least-privilege SA)..."
ENV_VARS="GOOGLE_CLOUD_PROJECT=${PROJECT_ID},FIRESTORE_DATABASE=${DATABASE_ID},SESSION_STATE_BACKEND=firestore,ADK_SESSION_BACKEND=firestore,SESSION_STATE_ALLOW_DEV_HEADERS=false,SESSION_STATE_ALLOW_DEV_FALLBACK=false"
if [[ -n "${AGENT_MODULE}" ]]; then
  ENV_VARS="${ENV_VARS},ADK_AGENT_MODULE=${AGENT_MODULE}"
fi

# Default: --no-allow-unauthenticated (place behind Cloud IAP or authenticated frontend gateway).
# Pass ALLOW_UNAUTHENTICATED=true only if using Firebase JWT verification directly at app layer.
AUTH_FLAG="--no-allow-unauthenticated"
if [[ "${ALLOW_UNAUTHENTICATED:-false}" == "true" ]]; then
  AUTH_FLAG="--allow-unauthenticated"
fi

gcloud run deploy "${SERVICE_NAME}" \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --image="${IMAGE_URI}" \
  --service-account="${SA_EMAIL}" \
  --min-instances=1 \
  --max-instances=10 \
  --memory=1Gi \
  --cpu=1 \
  --timeout=120 \
  --set-env-vars="${ENV_VARS}" \
  ${AUTH_FLAG} \
  --quiet

SERVICE_URL="$(gcloud run services describe "${SERVICE_NAME}" --project="${PROJECT_ID}" --region="${REGION}" --format='value(status.url)')"
echo "==> Deployed: ${SERVICE_URL}"
echo "==> Readiness endpoint: ${SERVICE_URL}/readyz"
echo "==> OpenAPI docs:       ${SERVICE_URL}/docs"
