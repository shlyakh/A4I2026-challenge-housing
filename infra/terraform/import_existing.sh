#!/usr/bin/env bash
# Import existing gcloud-provisioned Firestore, IAM, Artifact Registry, and Cloud Run
# resources into Terraform state so all subsequent updates are managed cleanly via IaC.
#
# Usage:
#   cd infra/terraform
#   terraform init
#   bash import_existing.sh <GCP_PROJECT_ID> [REGION] [DATABASE_ID] [SERVICE_NAME] [SA_NAME] [AR_REPO]

set -euo pipefail

PROJECT_ID="${1:?Pass GCP_PROJECT_ID as arg 1}"
REGION="${2:-us-central1}"
DATABASE_ID="${3:-(default)}"
SERVICE_NAME="${4:-housing-state-backend}"
SA_NAME="${5:-housing-state-backend}"
AR_REPO="${6:-a4i-housing}"

SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

import_if_missing() {
  local addr="$1"
  local id="$2"
  if terraform state show "${addr}" >/dev/null 2>&1; then
    echo "    Already in state: ${addr}"
  else
    echo "==> Importing ${addr}..."
    terraform import -var="project_id=${PROJECT_ID}" -var="region=${REGION}" "${addr}" "${id}" || \
      echo "    (Skipped ${addr} — resource may not exist yet and will be created on apply.)"
  fi
}

import_if_missing "google_firestore_database.state_db" "projects/${PROJECT_ID}/databases/${DATABASE_ID}"
import_if_missing "google_service_account.backend" "projects/${PROJECT_ID}/serviceAccounts/${SA_EMAIL}"
import_if_missing "google_artifact_registry_repository.housing" "projects/${PROJECT_ID}/locations/${REGION}/repositories/${AR_REPO}"
import_if_missing "google_firestore_field.idempotency_ttl" "projects/${PROJECT_ID}/databases/${DATABASE_ID}/collectionGroups/idempotency/fields/expires_at"
import_if_missing "google_firestore_field.sessions_ttl" "projects/${PROJECT_ID}/databases/${DATABASE_ID}/collectionGroups/sessions/fields/expires_at"

for ROLE in \
  roles/datastore.user \
  roles/aiplatform.user \
  roles/bigquery.dataViewer \
  roles/bigquery.jobUser \
  roles/logging.logWriter; do
  import_if_missing "google_project_iam_member.backend_roles[\"${ROLE}\"]" "${PROJECT_ID} ${ROLE} serviceAccount:${SA_EMAIL}"
done

import_if_missing "google_cloud_run_v2_service.backend[0]" "projects/${PROJECT_ID}/locations/${REGION}/services/${SERVICE_NAME}"

echo ""
echo "==> Import complete! Run 'terraform plan' to verify zero unexpected diffs."
