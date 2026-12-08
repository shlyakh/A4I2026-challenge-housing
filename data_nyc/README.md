# data_nyc/

New York City–only (`metro_area = 'New York'`, `state_code = 'NY'`, state FIPS `'36'`) GeoParquet slice of the five starter tables in [`data/`](../data/README.md). Every file preserves the exact Arrow/Parquet column types, compression codecs, and GeoParquet v1.0.0 spherical WKB `geo` schema metadata (`tract_geom` and `property_geom`) expected by [`notebooks/c_housing_01_load_explore.ipynb`](../notebooks/c_housing_01_load_explore.ipynb) and BigQuery native `GEOGRAPHY` loads.

## Reproducing this slice

From the repository root, run [`scripts/slice_data_nyc.py`](../scripts/slice_data_nyc.py) in any Python environment with `pyarrow` installed:

```bash
python scripts/slice_data_nyc.py
```

The script filters each `data/*.parquet` table to `metro_area == 'New York'`, preserves GeoParquet v1.0.0 `geo` metadata and original column codecs, writes `data_nyc/*.parquet`, and verifies schemas, primary keys, 11-character `'36*'` tract GEOIDs, 5-character `'36*'` county FIPS codes, and cross-table foreign keys.

To point [`notebooks/c_housing_01_load_explore.ipynb`](../notebooks/c_housing_01_load_explore.ipynb) directly at `data_nyc/`, set `METRO = "New York"` and `A4I_DATA_DIR=data_nyc` (or `../data_nyc` when running from `notebooks/`).

## File inventory (`data/` 6 metros vs. `data_nyc/` New York only)

| File | Columns | Rows (`data/` → `data_nyc/`) | Size in bytes (`data/` → `data_nyc/`) | Delta | Codec | GeoParquet `geo` column |
|---|---:|---:|---:|---:|---|---|
| `acs_tract_housing_tenure.parquet` | 24 | 378 → **168** | 87,984 → **40,292** | -54.2% | `ZSTD` | `tract_geom` (WKB, spherical) |
| `court_eviction_filings.parquet` | 11 | 1,512 → **672** | 26,627 → **14,559** | -45.3% | `ZSTD` | — |
| `municipal_311_housing_complaints.parquet` | 17 | 1,044 → **174** | 129,912 → **22,100** | -83.0% | `SNAPPY` | `property_geom` (WKB, spherical) |
| `rental_relief_program_bulletins.parquet` | 13 | 24 → **4** | 9,564 → **6,641** | -30.6% | `ZSTD` | — |
| `municipal_housing_ordinance_statutes.parquet` | 8 | 18 → **3** | 7,051 → **4,646** | -34.1% | `ZSTD` | — |
| **Total** | — | **2,976 → 1,021** | **261,138 → 88,238** | **-66.2%** | — | — |

## NYC data summary

### 1. Census tracts & boroughs (`acs_tract_housing_tenure.parquet` — 168 rows)

- **Provenance:** Real public US Census ACS 5-Year estimates (`B25070` / `B19013`) joined with TIGER/Line tract polygons.
- **Boroughs / counties covered (4 counties, 42 tracts each = 168 tracts):**
  - **Bronx** (`Bronx County`, `county_fips = '36005'`): 42 tracts
  - **Brooklyn** (`Kings County`, `county_fips = '36047'`): 42 tracts
  - **Manhattan** (`New York County`, `county_fips = '36061'`): 42 tracts
  - **Queens** (`Queens County`, `county_fips = '36081'`): 42 tracts
  - *(Richmond County / Staten Island `36085` is not part of the pre-staged starter sample.)*
- **Aggregate tenure & rent burden across the 168 tracts:** `1,187,042` residents, `514,401` households, `437,111` renter-occupied units, `106,247` moderately rent-burdened renter households (`30–49%` of income, `24.3%`), and `110,368` severely rent-burdened renter households (`50%+` of income, `25.2%`).
- **Responsible-AI rule:** Keep `audit_black_share`, `audit_hispanic_share`, `audit_asian_share`, `audit_indigenous_share`, and `audit_white_share` strictly out of risk scoring, retrieval, and LLM prompts; use them only for the post-output Equity Audit.

### 2. Quarterly eviction filings (`court_eviction_filings.parquet` — 672 rows)

- **Provenance:** `[Modeled]` quarterly tract eviction counts calibrated to county civil-court aggregates and ACS severe rent burden (`100%` FK match to all `168` NYC tracts).
- **Grain (`168 tracts × 4 quarters = 672 rows`):** Pre-aggregate by `census_tract_geoid` before joining to 311 complaints to avoid 4× row inflation.
  - `2025-Q3`: 168 rows (`9,407` nonpayment + `1,926` holdover/no-fault = `11,333` filings; `3,004` default judgments)
  - `2025-Q4`: 168 rows (`9,424` nonpayment + `1,911` holdover/no-fault = `11,335` filings; `2,997` default judgments)
  - `2026-Q1`: 168 rows (`9,560` nonpayment + `1,934` holdover/no-fault = `11,494` filings; `3,139` default judgments)
  - `2026-Q2`: 168 rows (`9,400` nonpayment + `1,909` holdover/no-fault = `11,309` filings; `3,189` default judgments)
  - **4-quarter total:** `45,471` modeled filings (`37,791` nonpayment + `7,680` holdover/no-fault) and `12,329` default judgments.

### 3. Municipal 311 / HPD housing complaints (`municipal_311_housing_complaints.parquet` — 174 rows)

- **Provenance & FK coverage:** Spans `43` distinct NYC census tracts (`100%` FK match to `acs_tract_housing_tenure`, `agency_code = 'NYCHPD'`), redacted to the 100-block (`block_address`) with zero residual PII matches.
- **Open vs. closed residential complaints (165 real rows):**
  - **165 open real residential complaints** (`property_type = 'Residential'`, `inspection_status = 'Open - HPD Class Violation'`, `closed_date IS NULL`, sourced from NYC Open Data HPD Violations `wvxf-dwi5`).
  - **0 closed real residential complaints** (all closed residential rows in the NYC slice are planted decoys below).
- **9 planted `[Planted Case]` decoys (`DECOY-*`)** testing post-`VECTOR_SEARCH` eligibility filtering (`property_type = 'Residential' AND closed_date IS NULL`):
  - **3 Commercial open:** `property_type = 'Commercial'`, `inspection_status = 'Open - Notice Issued'`, `closed_date IS NULL`
  - **3 Residential closed/abated:** `property_type = 'Residential'`, `inspection_status = 'Closed - Abated'`, `closed_date IS NOT NULL`
  - **3 Residential closed/no-violation:** `property_type = 'Residential'`, `inspection_status = 'Closed - No Violation'`, `closed_date IS NOT NULL`

### 4. Emergency rental relief bulletins (`rental_relief_program_bulletins.parquet` — 4 rows)

- **2 general arrears/stabilization programs (`requires_open_habitability_case = false`):**
  - `BUL-NY-01` — NYC Human Resources Administration Emergency Assistance (One Shot Deal)
  - `BUL-NY-03` — CityFHEPS Prevention & Housing Court Arrears Pathway
- **2 habitability-contingent programs (`requires_open_habitability_case = true`):**
  - `BUL-NY-02` — NYC Local Law 136 Right to Counsel & HPD Class C Spiegel Defense
  - `BUL-NY-04` — Emergency Repair Program Tenant Stabilization & Escrow Clinic

### 5. Municipal & state housing statutes (`municipal_housing_ordinance_statutes.parquet` — 3 rows)

- `STAT-NY-01` (`New York City`, `NYC Admin. Code § 26-1302 & § 27-2115`) — NYC Right to Counsel & Housing Maintenance Code Hazard Classes
- `STAT-NY-02` (`State of New York`, `NY RPAPL § 711(2) & RPL § 235-b`) — New York 14-Day Written Rent Demand & Warranty of Habitability
- `STAT-NY-03` (`State of New York`, `NY Social Services Law § 143-b & MDL § 302-a`) — Spiegel Law & Rent-Impairing Violation Complete Defense

### 6. Spatial bounding boxes (`[min_lon, min_lat, max_lon, max_lat]`)

- **`acs_tract_housing_tenure` (`tract_geom` WKB polygons):** `[-74.025400, 40.573198, -73.741148, 40.880783]`
  - Tract centroid `longitude` / `latitude` columns: `[-74.021887, 40.574108, -73.747533, 40.876856]`
- **`municipal_311_housing_complaints` (`property_geom` WKB points & `longitude` / `latitude` columns):** `[-74.082929, 40.600869, -73.830366, 40.893933]`
- **Combined NYC spatial envelope across all geometries:** `[-74.082929, 40.573198, -73.741148, 40.893933]`
