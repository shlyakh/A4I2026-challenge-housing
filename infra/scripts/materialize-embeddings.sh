#!/usr/bin/env bash
#
# Materializes BigQuery vector embeddings for all three semantic tables
# (matching notebooks/c_housing_02_byod_bq_embed.ipynb on the data branch):
#   1. complaints_embedded  (retaining created_date, latitude, longitude, property_geom, data_provenance)
#   2. bulletins_embedded
#   3. statutes_embedded
# Then runs a post-filtered VECTOR_SEARCH smoke test verifying 0 DECOY-* leaks.
#
# Usage:
#   bash infra/scripts/materialize-embeddings.sh
#
set -euo pipefail

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:-$(gcloud config get-value project 2>/dev/null || true)}"
DATASET="${A4I_DATASET:-a4i_housing}"
LOCATION="${A4I_LOCATION:-US}"
CONNECTION_ID="${A4I_VERTEX_CONNECTION:-us.a4i-vertex}"
EMBEDDING_MODEL="${A4I_EMBEDDING_MODEL:-gemini-embedding-2}"

if [[ -z "${PROJECT_ID}" || "${PROJECT_ID}" == "(unset)" ]]; then
  echo "ERROR: No GCP project configured. Set GOOGLE_CLOUD_PROJECT or run gcloud config set project." >&2
  exit 1
fi

echo "Materializing BigQuery embeddings:"
echo "  Project    : ${PROJECT_ID}"
echo "  Dataset    : ${DATASET} (${LOCATION})"
echo "  Connection : ${CONNECTION_ID}"
echo "  Model      : ${EMBEDDING_MODEL}"
echo

echo "1/4 Creating ${PROJECT_ID}.${DATASET}.complaints_embedded..."
bq --project_id="${PROJECT_ID}" --location="${LOCATION}" query --use_legacy_sql=false --format=none "
CREATE OR REPLACE TABLE \`${PROJECT_ID}.${DATASET}.complaints_embedded\` AS
SELECT
  request_id,
  state_code,
  metro_area,
  census_tract_geoid,
  block_address,
  property_type,
  raw_complaint_type,
  inspection_status,
  created_date,
  closed_date,
  latitude,
  longitude,
  property_geom,
  complaint_narrative,
  data_provenance,
  embedded.result AS embedding
FROM (
  SELECT *,
    AI.EMBED(
      complaint_narrative,
      connection_id => '${CONNECTION_ID}',
      endpoint => '${EMBEDDING_MODEL}'
    ) AS embedded
  FROM \`${PROJECT_ID}.${DATASET}.municipal_311_housing_complaints\`
)
WHERE embedded.status = '';
"

echo "2/4 Creating ${PROJECT_ID}.${DATASET}.bulletins_embedded..."
bq --project_id="${PROJECT_ID}" --location="${LOCATION}" query --use_legacy_sql=false --format=none "
CREATE OR REPLACE TABLE \`${PROJECT_ID}.${DATASET}.bulletins_embedded\` AS
SELECT
  bulletin_id,
  state_code,
  metro_area,
  service_region,
  program_name,
  administering_agency,
  funding_stream,
  requires_open_habitability_case,
  residential_tenants_only,
  intake_url,
  effective_date,
  raw_bulletin_text,
  data_provenance,
  embedded.result AS embedding
FROM (
  SELECT *,
    AI.EMBED(
      CONCAT(program_name, ': ', raw_bulletin_text),
      connection_id => '${CONNECTION_ID}',
      endpoint => '${EMBEDDING_MODEL}'
    ) AS embedded
  FROM \`${PROJECT_ID}.${DATASET}.rental_relief_program_bulletins\`
)
WHERE embedded.status = '';
"

echo "3/4 Creating ${PROJECT_ID}.${DATASET}.statutes_embedded..."
bq --project_id="${PROJECT_ID}" --location="${LOCATION}" query --use_legacy_sql=false --format=none "
CREATE OR REPLACE TABLE \`${PROJECT_ID}.${DATASET}.statutes_embedded\` AS
SELECT
  statute_section_id,
  state_code,
  metro_area,
  jurisdiction,
  code_citation,
  ordinance_title,
  raw_statute_text,
  data_provenance,
  embedded.result AS embedding
FROM (
  SELECT *,
    AI.EMBED(
      CONCAT(code_citation, ' - ', ordinance_title, ': ', raw_statute_text),
      connection_id => '${CONNECTION_ID}',
      endpoint => '${EMBEDDING_MODEL}'
    ) AS embedded
  FROM \`${PROJECT_ID}.${DATASET}.municipal_housing_ordinance_statutes\`
)
WHERE embedded.status = '';
"

echo "4/4 Verifying row counts and post-filtered VECTOR_SEARCH (0 DECOY-* leaks)..."
for tbl in complaints_embedded bulletins_embedded statutes_embedded; do
  rows="$(bq --project_id="${PROJECT_ID}" --location="${LOCATION}" query --use_legacy_sql=false --format=csv \
    "SELECT COUNT(*) FROM \`${PROJECT_ID}.${DATASET}.${tbl}\`" | tail -n 1)"
  echo "  ${tbl}: ${rows} rows"
  if [[ "${rows}" == "0" ]]; then
    echo "ERROR: ${tbl} has 0 rows. Verify ${CONNECTION_ID} has roles/aiplatform.user." >&2
    exit 1
  fi
done

DECOY_LEAKS="$(bq --project_id="${PROJECT_ID}" --location="${LOCATION}" query --use_legacy_sql=false --format=csv "
SELECT COUNTIF(STARTS_WITH(base.request_id, 'DECOY-')) AS decoy_leaks
FROM VECTOR_SEARCH(
  TABLE \`${PROJECT_ID}.${DATASET}.complaints_embedded\`,
  'embedding',
  (
    SELECT AI.EMBED(
      'no heat in apartment radiators stone cold and ceiling leaking onto electrical box',
      connection_id => '${CONNECTION_ID}',
      endpoint => '${EMBEDDING_MODEL}'
    ).result AS query_vec
  ),
  query_column_to_search => 'query_vec',
  top_k => 15,
  options => '{\"use_brute_force\":true}'
)
WHERE base.property_type = 'Residential'
  AND base.closed_date IS NULL
  AND STARTS_WITH(base.inspection_status, 'Open')
" | tail -n 1)"

echo "  Post-filtered DECOY-* leaks: ${DECOY_LEAKS}"
if [[ "${DECOY_LEAKS}" != "0" ]]; then
  echo "ERROR: Expected 0 DECOY-* rows after Residential + Open filter, found ${DECOY_LEAKS}." >&2
  exit 1
fi

echo
echo "All BigQuery Vector Search tables are ready in ${PROJECT_ID}.${DATASET}."
