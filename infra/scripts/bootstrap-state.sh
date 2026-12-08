#!/usr/bin/env bash
#
# Idempotently bootstraps the GCS bucket for Terraform remote state and enables
# the minimum APIs required to run Google Cloud Build pipelines.
#
# Usage:
#   bash infra/scripts/bootstrap-state.sh [REGION]
#
set -euo pipefail

REGION="${1:-us-central1}"
PROJECT_ID="${GOOGLE_CLOUD_PROJECT:-$(gcloud config get-value project 2>/dev/null || true)}"

if [[ -z "${PROJECT_ID}" || "${PROJECT_ID}" == "(unset)" ]]; then
  echo "ERROR: No GCP project configured. Run: gcloud config set project YOUR_PROJECT_ID" >&2
  exit 1
fi

STATE_BUCKET="${PROJECT_ID}-tfstate"

echo "Bootstrapping Terraform remote state for project: ${PROJECT_ID}"
echo "  Region       : ${REGION}"
echo "  State bucket : gs://${STATE_BUCKET}"
echo

echo "1/3 Enabling bootstrap APIs (storage, cloudbuild, cloudresourcemanager)..."
gcloud services enable \
  storage.googleapis.com \
  cloudbuild.googleapis.com \
  cloudresourcemanager.googleapis.com \
  --project="${PROJECT_ID}"

echo "2/3 Ensuring GCS state bucket exists..."
if gcloud storage buckets describe "gs://${STATE_BUCKET}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  echo "  Bucket gs://${STATE_BUCKET} already exists - reusing it."
else
  gcloud storage buckets create "gs://${STATE_BUCKET}" \
    --project="${PROJECT_ID}" \
    --location="${REGION}" \
    --uniform-bucket-level-access \
    --public-access-prevention
  echo "  Created gs://${STATE_BUCKET}"
fi

echo "3/3 Enabling object versioning on state bucket..."
gcloud storage buckets update "gs://${STATE_BUCKET}" \
  --versioning

echo
echo "Bootstrap complete."
echo "Next steps:"
echo "  1. Run Terraform via Cloud Build:"
echo "       gcloud builds submit --config=cloudbuild/infra-plan.yaml ."
echo "       gcloud builds submit --config=cloudbuild/infra-apply.yaml ."
echo "  2. Or initialize locally:"
echo "       cd infra/terraform && terraform init -backend-config=\"bucket=${STATE_BUCKET}\""
