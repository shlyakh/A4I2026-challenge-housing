#!/usr/bin/env bash
#
# Loads pre-built PII-free NYC BYOD Parquet files from data_nyc_byod/ (when present),
# runs dual-layer spatial tract join + PLUTO enrichment on byod_hpd_open_bldg,
# creates byod_v_311_hpd_corroboration and byod_v_heat_season_lows (NOAA Central Park),
# and enforces all ANTIGRAVITY_BYOD_NYC.md PII/schema/governance checks.
#
# Matches notebooks/c_housing_02_byod_bq_embed.ipynb (Cells 4, 6, 10).
#
# Usage:
#   bash infra/scripts/build-byod-layer.sh
#
set -euo pipefail

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:-$(gcloud config get-value project 2>/dev/null || true)}"
DATASET="${A4I_DATASET:-a4i_housing}"
LOCATION="${A4I_LOCATION:-US}"

if [[ -z "${PROJECT_ID}" || "${PROJECT_ID}" == "(unset)" ]]; then
  echo "ERROR: No GCP project configured. Set GOOGLE_CLOUD_PROJECT or run gcloud config set project." >&2
  exit 1
fi

echo "Building NYC BYOD layer in ${PROJECT_ID}.${DATASET} (${LOCATION})"

# 1. Load pre-built BYOD Parquet tables if data_nyc_byod/ is present on this branch
BYOD_LOADED=0
if [[ -d data_nyc_byod ]]; then
  echo "1/4 Loading pre-built BYOD Parquet tables from data_nyc_byod/..."
  for tbl in byod_hpd_open_bldg byod_pluto_residential_lots byod_hpd_conh byod_rules byod_nyc_nta_2020; do
    if [[ -f "data_nyc_byod/${tbl}.parquet" ]]; then
      echo "  loading ${DATASET}.${tbl}..."
      bq --project_id="${PROJECT_ID}" --location="${LOCATION}" load \
        --source_format=PARQUET --replace \
        "${DATASET}.${tbl}" "data_nyc_byod/${tbl}.parquet"
      BYOD_LOADED=1
    fi
  done
else
  echo "1/4 data_nyc_byod/ not present on this branch; skipping BYOD Parquet load."
fi

# 2. Dual-layer spatial tract + NYC 2020 NTA join, PLUTO enrichment, materialized neighborhood table & corroboration view
if [[ "${BYOD_LOADED}" -eq 1 ]]; then
  echo "2/4 Converting NTA polygons, enriching byod_hpd_open_bldg, and materializing byod_neighborhood_summary..."
  bq --project_id="${PROJECT_ID}" --location="${LOCATION}" query --use_legacy_sql=false --format=none "
CREATE OR REPLACE TABLE \`${PROJECT_ID}.${DATASET}.byod_nyc_nta_2020\`
CLUSTER BY nta_geom AS
SELECT
  * EXCEPT (nta_geom_geojson),
  ST_GEOGFROMGEOJSON(nta_geom_geojson, make_valid => TRUE) AS nta_geom
FROM \`${PROJECT_ID}.${DATASET}.byod_nyc_nta_2020\`;
"

  bq --project_id="${PROJECT_ID}" --location="${LOCATION}" query --use_legacy_sql=false --format=none "
CREATE OR REPLACE TABLE \`${PROJECT_ID}.${DATASET}.byod_tract_nta_crosswalk\` AS
SELECT
  t.census_tract_geoid,
  n.nta2020,
  n.nta_label,
  n.cdta2020,
  n.cdta_label,
  n.borough,
  'Derived spatial crosswalk: starter acs_tract_housing_tenure centroid -> NYC 2020 NTA (9nt8-h7nd)' AS data_provenance
FROM \`${PROJECT_ID}.${DATASET}.acs_tract_housing_tenure\` t
LEFT JOIN \`${PROJECT_ID}.${DATASET}.byod_nyc_nta_2020\` n
  ON ST_CONTAINS(n.nta_geom, ST_GEOGPOINT(t.longitude, t.latitude))
QUALIFY ROW_NUMBER() OVER (PARTITION BY t.census_tract_geoid ORDER BY n.nta2020) = 1;
"

  bq --project_id="${PROJECT_ID}" --location="${LOCATION}" query --use_legacy_sql=false --format=none "
CREATE OR REPLACE TABLE \`${PROJECT_ID}.${DATASET}.byod_hpd_open_bldg\`
CLUSTER BY nta2020, bldg_geom AS
SELECT
  COALESCE(starter.census_tract_geoid, LPAD(pub.geo_id, 11, '0')) AS census_tract_geoid,
  starter.census_tract_geoid IS NOT NULL AS in_starter_168_tract,
  n.nta2020,
  n.nta_label,
  n.cdta2020,
  n.cdta_label,
  n.borough,
  b.* EXCEPT (data_provenance),
  p.unitsres,
  p.yearbuilt,
  p.bldgclass,
  ROUND(SAFE_DIVIDE(b.open_b + b.open_c, NULLIF(p.unitsres, 0)), 4) AS open_bc_per_unit,
  p.likely_rent_stabilized_era,
  CONCAT(b.data_provenance, ' Spatially joined to tracts + NYC 2020 NTAs (9nt8-h7nd) and enriched with PLUTO 64uk-42ks.') AS data_provenance
FROM \`${PROJECT_ID}.${DATASET}.byod_hpd_open_bldg\` b
LEFT JOIN \`${PROJECT_ID}.${DATASET}.acs_tract_housing_tenure\` starter
  ON ST_CONTAINS(starter.tract_geom, b.bldg_geom)
LEFT JOIN \`bigquery-public-data.geo_census_tracts.census_tracts_new_york\` pub
  ON starter.census_tract_geoid IS NULL
 AND ST_CONTAINS(pub.tract_geom, b.bldg_geom)
LEFT JOIN \`${PROJECT_ID}.${DATASET}.byod_nyc_nta_2020\` n
  ON ST_CONTAINS(n.nta_geom, b.bldg_geom)
LEFT JOIN \`${PROJECT_ID}.${DATASET}.byod_pluto_residential_lots\` p
  ON b.bbl = p.bbl
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY b.bbl
  ORDER BY (starter.census_tract_geoid IS NOT NULL) DESC, COALESCE(starter.census_tract_geoid, pub.geo_id), n.nta2020
) = 1;
"

  bq --project_id="${PROJECT_ID}" --location="${LOCATION}" query --use_legacy_sql=false --format=none "
CREATE OR REPLACE TABLE \`${PROJECT_ID}.${DATASET}.byod_neighborhood_summary\`
CLUSTER BY borough, nta2020 AS
WITH hpd_nta AS (
  SELECT
    nta2020,
    COUNT(*) AS hpd_buildings_with_open_viols,
    SUM(open_a) AS open_a_total,
    SUM(open_b) AS open_b_total,
    SUM(open_c) AS open_c_total,
    SUM(open_b + open_c) AS open_bc_total,
    SUM(open_rent_impairing) AS open_rent_impairing_total,
    SUM(open_rent_impairing_6m_plus) AS open_rent_impairing_6m_plus_total,
    SUM(open_heat_hotwater) AS open_heat_hotwater_total,
    SUM(IFNULL(unitsres, 0)) AS hpd_matched_pluto_units,
    COUNTIF(likely_rent_stabilized_era) AS likely_rent_stabilized_bldgs
  FROM \`${PROJECT_ID}.${DATASET}.byod_hpd_open_bldg\`
  WHERE nta2020 IS NOT NULL
  GROUP BY nta2020
),
conh_nta AS (
  SELECT b.nta2020, COUNT(DISTINCT c.bbl) AS conh_pilot_buildings
  FROM \`${PROJECT_ID}.${DATASET}.byod_hpd_conh\` c
  JOIN \`${PROJECT_ID}.${DATASET}.byod_hpd_open_bldg\` b USING (bbl)
  WHERE b.nta2020 IS NOT NULL
  GROUP BY b.nta2020
),
evict_tract AS (
  SELECT
    census_tract_geoid,
    SUM(nonpayment_filings_count + holdover_or_no_fault_filings_count) AS annual_eviction_filings
  FROM \`${PROJECT_ID}.${DATASET}.court_eviction_filings\`
  GROUP BY census_tract_geoid
),
starter_nta AS (
  SELECT
    x.nta2020,
    COUNT(DISTINCT a.census_tract_geoid) AS starter_tracts_in_nta,
    SUM(a.renter_occupied_units) AS starter_renter_units,
    ROUND(SAFE_DIVIDE(SUM(a.renter_hh_rent_50_pct_plus_count), NULLIF(SUM(a.renter_occupied_units), 0)), 4) AS starter_severe_rent_burden_rate,
    ROUND(1000.0 * SAFE_DIVIDE(SUM(IFNULL(e.annual_eviction_filings, 0)), NULLIF(SUM(a.renter_occupied_units), 0)), 2) AS starter_evictions_per_1k_renters
  FROM \`${PROJECT_ID}.${DATASET}.byod_tract_nta_crosswalk\` x
  JOIN \`${PROJECT_ID}.${DATASET}.acs_tract_housing_tenure\` a USING (census_tract_geoid)
  LEFT JOIN evict_tract e USING (census_tract_geoid)
  WHERE x.nta2020 IS NOT NULL
  GROUP BY x.nta2020
)
SELECT
  n.nta2020,
  n.nta_label,
  n.cdta2020,
  n.cdta_label,
  n.borough,
  IFNULL(h.hpd_buildings_with_open_viols, 0) AS hpd_buildings_with_open_viols,
  IFNULL(h.open_b_total, 0) AS open_b_total,
  IFNULL(h.open_c_total, 0) AS open_c_total,
  IFNULL(h.open_bc_total, 0) AS open_bc_total,
  IFNULL(h.open_rent_impairing_6m_plus_total, 0) AS open_rent_impairing_6m_plus_total,
  IFNULL(h.open_heat_hotwater_total, 0) AS open_heat_hotwater_total,
  IFNULL(h.hpd_matched_pluto_units, 0) AS hpd_matched_pluto_units,
  ROUND(100.0 * SAFE_DIVIDE(h.open_bc_total, NULLIF(h.hpd_matched_pluto_units, 0)), 2) AS open_bc_per_100_units,
  IFNULL(h.likely_rent_stabilized_bldgs, 0) AS likely_rent_stabilized_bldgs,
  IFNULL(co.conh_pilot_buildings, 0) AS conh_pilot_buildings,
  IFNULL(s.starter_tracts_in_nta, 0) AS starter_tracts_in_nta,
  s.starter_severe_rent_burden_rate,
  s.starter_evictions_per_1k_renters,
  'Materialized table: NYC 2020 NTAs (9nt8-h7nd) joined with byod_hpd_open_bldg, byod_hpd_conh, and starter ACS/eviction sample' AS data_provenance
FROM \`${PROJECT_ID}.${DATASET}.byod_nyc_nta_2020\` n
LEFT JOIN hpd_nta h USING (nta2020)
LEFT JOIN conh_nta co USING (nta2020)
LEFT JOIN starter_nta s USING (nta2020)
WHERE n.borocode IN ('1', '2', '3', '4', '5');
"

  bq --project_id="${PROJECT_ID}" --location="${LOCATION}" query --use_legacy_sql=false --format=none "
CREATE OR REPLACE VIEW \`${PROJECT_ID}.${DATASET}.byod_v_neighborhood_summary\` AS
SELECT * FROM \`${PROJECT_ID}.${DATASET}.byod_neighborhood_summary\`;
"

  bq --project_id="${PROJECT_ID}" --location="${LOCATION}" query --use_legacy_sql=false --format=none "
CREATE OR REPLACE VIEW \`${PROJECT_ID}.${DATASET}.byod_v_311_hpd_corroboration\` AS
SELECT
  c.request_id,
  c.block_address AS starter_block_address,
  c.census_tract_geoid,
  x.nta2020,
  x.nta_label,
  x.borough,
  c.property_type,
  c.inspection_status,
  c.closed_date,
  COUNTIF(ST_DWITHIN(b.bldg_geom, c.property_geom, 120)) AS nearby_hpd_buildings_120m,
  IFNULL(SUM(IF(ST_DWITHIN(b.bldg_geom, c.property_geom, 120), b.open_b, 0)), 0) AS nearby_open_b_120m,
  IFNULL(SUM(IF(ST_DWITHIN(b.bldg_geom, c.property_geom, 120), b.open_c, 0)), 0) AS nearby_open_c_120m,
  IFNULL(SUM(IF(ST_DWITHIN(b.bldg_geom, c.property_geom, 120), b.open_rent_impairing, 0)), 0) AS nearby_open_rent_impairing_120m,
  IFNULL(SUM(IF(ST_DWITHIN(b.bldg_geom, c.property_geom, 120), b.open_heat_hotwater, 0)), 0) AS nearby_open_heat_hotwater_120m,
  COUNT(b.bbl) AS nearby_hpd_buildings_400m,
  IFNULL(SUM(b.open_c), 0) AS nearby_open_c_400m,
  MAX(b.latest_nov_date) AS latest_nearby_nov_date,
  'Derived view: starter 311 left-joined to byod_hpd_open_bldg within 120m (same-block) and 400m (5-min walk)' AS data_provenance
FROM \`${PROJECT_ID}.${DATASET}.municipal_311_housing_complaints\` c
LEFT JOIN \`${PROJECT_ID}.${DATASET}.byod_tract_nta_crosswalk\` x USING (census_tract_geoid)
LEFT JOIN \`${PROJECT_ID}.${DATASET}.byod_hpd_open_bldg\` b
  ON ST_DWITHIN(b.bldg_geom, c.property_geom, 400)
GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9;
"
else
  echo "2/4 Skipping HPD/PLUTO enrichment (no BYOD Parquet files loaded)."
fi

# 3. NOAA Central Park heat-season lows view (zero-download, always safe to create)
echo "3/4 Creating NOAA Central Park view byod_v_heat_season_lows..."
bq --project_id="${PROJECT_ID}" --location="${LOCATION}" query --use_legacy_sql=false --format=none "
CREATE OR REPLACE VIEW \`${PROJECT_ID}.${DATASET}.byod_v_heat_season_lows\` AS
WITH raw_obs AS (
  SELECT date, element, value
  FROM \`bigquery-public-data.ghcn_d.ghcnd_2025\`
  WHERE id = 'USW00094728'
    AND element IN ('TMIN', 'TMAX')
    AND qflag IS NULL
    AND date >= DATE('2025-10-01')
  UNION ALL
  SELECT date, element, value
  FROM \`bigquery-public-data.ghcn_d.ghcnd_2026\`
  WHERE id = 'USW00094728'
    AND element IN ('TMIN', 'TMAX')
    AND qflag IS NULL
    AND date >= DATE('2025-10-01')
),
pivoted AS (
  SELECT
    date,
    ROUND((MAX(IF(element = 'TMIN', value, NULL)) / 10.0) * 9.0 / 5.0 + 32.0, 1) AS tmin_f,
    ROUND((MAX(IF(element = 'TMAX', value, NULL)) / 10.0) * 9.0 / 5.0 + 32.0, 1) AS tmax_f
  FROM raw_obs
  GROUP BY date
)
SELECT
  date,
  tmin_f,
  tmax_f,
  tmin_f < 55.0 AS below_55_low,
  tmax_f < 55.0 AS full_day_below_55,
  'Public: NOAA GHCN-Daily (bigquery-public-data.ghcn_d, station USW00094728 Central Park, qflag IS NULL)' AS data_provenance
FROM pivoted
WHERE EXTRACT(MONTH FROM date) IN (10, 11, 12, 1, 2, 3, 4, 5);
"

# 4. Automated PII, schema & governance gate across all byod_* objects
echo "4/4 Running automated PII, schema, and governance gate on byod_* objects..."
VIOLATIONS="$(bq --project_id="${PROJECT_ID}" --location="${LOCATION}" query --use_legacy_sql=false --format=csv "
SELECT
  COUNTIF(REGEXP_CONTAINS(LOWER(column_name), r'apartment|story|name|novdescription|owner|respondent|^audit_')) AS forbidden_cols,
  COUNTIF(ENDS_WITH(table_name, '_raw')) AS raw_tables,
  COUNTIF(column_name IN ('bbl', 'census_tract_geoid') AND data_type != 'STRING') AS bad_key_types
FROM \`${PROJECT_ID}.${DATASET}.INFORMATION_SCHEMA.COLUMNS\`
WHERE STARTS_WITH(table_name, 'byod_')
" | tail -n 1)"

IFS=',' read -r FORBIDDEN_COLS RAW_TABLES BAD_KEY_TYPES <<<"${VIOLATIONS}"
echo "  forbidden_cols=${FORBIDDEN_COLS}, raw_tables=${RAW_TABLES}, bad_key_types=${BAD_KEY_TYPES}"

if [[ "${FORBIDDEN_COLS}" != "0" || "${RAW_TABLES}" != "0" || "${BAD_KEY_TYPES}" != "0" ]]; then
  echo "ERROR: BYOD governance gate failed (${VIOLATIONS})." >&2
  exit 1
fi

echo "NYC BYOD layer and governance checks passed."
