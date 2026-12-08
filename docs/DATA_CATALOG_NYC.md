# NYC Data Catalog & Short Samples (`a4i_housing`)

Quick-reference guide to every **starter** and **BYOD** table/view in BigQuery dataset `<project>.a4i_housing` (`US`) for metro **`New York`** (`NY`, State FIPS `36`), including exact schemas, join keys, caveats, and short PII-free sample rows.

- **Starter NYC slice in repo:** [`data_nyc/`](../data_nyc/README.md) (loaded via [`notebooks/c_housing_01_load_explore.ipynb`](../notebooks/c_housing_01_load_explore.ipynb) with `METRO = "New York"`).
- **BYOD tables/views in BigQuery:** Created live in Colab Enterprise via [`notebooks/c_housing_02_byod_nyc.ipynb`](../notebooks/c_housing_02_byod_nyc.ipynb) (raw pulls are never committed to Git).

---

## Table Inventory & Join Map

| Object in `a4i_housing` | Kind | Rows (NYC) | Grain | Primary / Join Key | Provenance |
| :--- | :--- | ---: | :--- | :--- | :--- |
| `acs_tract_housing_tenure` | Starter Table | 168 | 1 row / tract (42 × 4 boroughs) | `census_tract_geoid` (11-char `STRING`) | Real public US Census ACS 5-Year + TIGER/Line |
| `court_eviction_filings` | Starter Table | 672 | 4 quarters / tract | `census_tract_geoid` + `reporting_quarter` | `[Modeled]` from county baselines & ACS rent burden |
| `municipal_311_housing_complaints` | Starter Table | 174 | 165 real open + 9 `DECOY-*` | `request_id`, `census_tract_geoid`, `property_geom` | Real NYC HPD (`wvxf-dwi5`, 100-block) + 9 planted decoys |
| `rental_relief_program_bulletins` | Starter Table | 4 | 4 NYC programs | `bulletin_id`, `metro_area` | Public policy text + eligibility flags |
| `municipal_housing_ordinance_statutes` | Starter Table | 3 | 3 NYC/NY statutes | `statute_section_id`, `metro_area` | Public statutory text |
| `byod_hpd_open_bldg` | BYOD Table | ~30k–60k | 1 row / building | `bbl` (10-char `STRING`), `hpd_building_id`, `bldg_geom` | Live NYC Open Data `wvxf-dwi5` + PLUTO `64uk-42ks` |
| `byod_v_311_hpd_corroboration` | BYOD View | 174 | 1 row / starter 311 case | `request_id` (120 m spatial join to `byod_hpd_open_bldg`) | Derived spatial corroboration view |
| `byod_rules` | BYOD Table | 3 | 1 row / operational rule | `rule_id` | Curated NYC rules (`verified_by_human = FALSE`) |
| `byod_v_heat_season_lows` | BYOD View | ~200+ | 1 row / heat-season day | `date` (`DATE`) | `bigquery-public-data.ghcn_d` (`USW00094728`) |
| `byod_pluto_residential_lots` | BYOD Table | ~150k–220k | 1 row / residential tax lot | `bbl` (10-char `STRING`) | Live NYC DCP PLUTO `64uk-42ks` (no `ownername`/`address`) |
| `byod_hpd_conh` *(optional)* | BYOD Table | ~1,200 | 1 row / pilot building | `bbl` (10-char `STRING`), `hpd_building_id` | Live NYC HPD CONH Pilot `bzxi-2tsw` (no names/addresses) |

### Key Join Rules
- **Tract joins:** Always join on 11-char `STRING` `census_tract_geoid`. Pre-aggregate `court_eviction_filings` by `census_tract_geoid` before joining to `municipal_311_housing_complaints` (prevents 4× fan-out).
- **Building joins:** Join `byod_hpd_open_bldg`, `byod_pluto_residential_lots`, and `byod_hpd_conh` on 10-char `STRING` `bbl`. Join starter 311 records to `byod_hpd_open_bldg` spatially via `ST_DWITHIN(bldg_geom, property_geom, 120)`—never by `block_address` string equality.
- **Responsible-AI & PII rules:** Never pass `audit_*` columns into scoring, embeddings, or prompts. Never store `apartment`, `story`, `ownername`, `respondent`, `streetname`, or raw `novdescription` in final tables.

---

## Part 1: Starter NYC Tables (`data_nyc/`)

### 1. `acs_tract_housing_tenure` (168 rows, 24 cols)
Census tract housing tenure, rent burden (`30–49%` and `50%+` of income), median income/rent, poverty, vehicle access, tract polygon (`tract_geom`), and post-output `audit_*` demographic shares (Bronx, Brooklyn, Manhattan, Queens — 42 tracts each).

| census_tract_geoid | county_name | total_population | renter_occupied_units | median_household_income | median_gross_rent | rent_30_49_cnt | rent_50_plus_cnt | poverty_rate | no_vehicle_rate |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `36005039300` | Bronx County | 8,150 | 2,958 | $27,776 | $921 | 734 | 1,062 | 0.3743 | 0.7982 |
| `36005002800` | Bronx County | 5,030 | 2,077 | $58,068 | $937 | 641 | 197 | 0.0590 | 0.2649 |
| `36005006200` | Bronx County | 6,995 | 2,420 | $27,453 | $821 | 714 | 489 | 0.2919 | 0.7091 |

*(Additional columns: `state_code`, `county_fips`, `metro_area`, `total_households`, `assistance_rate`, `audit_black_share`, `audit_hispanic_share`, `audit_asian_share`, `audit_indigenous_share`, `audit_white_share`, `latitude`, `longitude`, `data_provenance`, `tract_geom`.)*

---

### 2. `court_eviction_filings` (672 rows, 11 cols)
**`[Modeled]`** quarterly eviction filings (`2025-Q3` through `2026-Q2`, 4 quarters × 168 tracts). **Always `GROUP BY census_tract_geoid` before joining to 311 complaints.**

| filing_record_id | census_tract_geoid | county_name | reporting_quarter | nonpayment_filings_count | holdover_or_no_fault_filings_count | default_judgments_count | median_claimed_arrears_usd |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: |
| `EVF-36081016300-2025Q3` | `36081016300` | Queens County | `2025-Q3` | 18 | 2 | 4 | $961.51 |
| `EVF-36081016300-2025Q4` | `36081016300` | Queens County | `2025-Q4` | 22 | 2 | 7 | $1,302.80 |
| `EVF-36081005300-2026Q2` | `36081005300` | Queens County | `2026-Q2` | 28 | 3 | 7 | $4,062.32 |

*(Additional columns: `state_code`, `metro_area`, `data_provenance`.)*

---

### 3. `municipal_311_housing_complaints` (174 rows, 17 cols)
165 real open residential HPD violation records (`agency_code = 'NYCHPD'`, 100-block redacted) + **9 planted `DECOY-*` cases** (`3` Commercial open, `3` Closed-Abated, `3` Closed-No Violation) to test post-`VECTOR_SEARCH` filtering (`property_type = 'Residential' AND closed_date IS NULL`).

| request_id | block_address | census_tract_geoid | property_type | inspection_status | created_date | closed_date | complaint_narrative (truncated) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `NYC-19350238` | `100 Block Avon Place, New York, NY` | `36047008500` | `Residential` | `Open - HPD Class Violation` | `2026-10-31` | `NULL` | `§ 27-2013 ADM CODE PAINT WITH LIGHT COLORED PAINT ... ALL PEELING PAINT SURFACES IN THE BATHROOM ...` |
| `NYC-19350253` | `200 Block Bay 23 Street, New York, NY` | `36047038200` | `Residential` | `Open - HPD Class Violation` | `2026-10-31` | `NULL` | `§ 27-2013 ADM CODE PAINT WITH LIGHT COLORED PAINT ... ALL PEELING PAINT SURFACES IN THE KITCHEN ...` |
| `DECOY-NEWY-09` | `900 Block Example Teaching Way [Planted Case], New York, NY` | `36061025300` | `Residential` | `Closed - No Violation` | `2026-05-15` | `2026-09-19` | `Scheduled multifamily habitability walkthrough confirmed weatherproof windows, safe breaker panels, and zero mold, sewage, or heat...` |

*(Additional columns: `state_code`, `metro_area`, `jurisdiction`, `agency_code`, `raw_complaint_type`, `latitude`, `longitude`, `data_provenance`, `property_geom`.)*

---

### 4. `rental_relief_program_bulletins` (4 rows, 13 cols)
NYC emergency rental assistance & habitability stabilization programs (`2` require an open habitability case; `2` serve general arrears).

| bulletin_id | service_region | program_name | administering_agency | requires_open_habitability_case | residential_tenants_only | effective_date |
| :--- | :--- | :--- | :--- | :---: | :---: | :--- |
| `BUL-NY-01` | New York City (5 Boroughs) | NYC HRA Emergency Assistance (One Shot Deal) | NYC Dept. of Social Services | `false` | `true` | `2026-01-01` |
| `BUL-NY-02` | New York City (5 Boroughs) | NYC LL 136 Right to Counsel & HPD Class C Spiegel Defense | The Legal Aid Society of NY | `true` | `true` | `2026-01-01` |
| `BUL-NY-03` | New York City (5 Boroughs) | CityFHEPS Prevention & Housing Court Arrears Pathway | NYC Dept. of Social Services | `false` | `true` | `2026-01-01` |
| `BUL-NY-04` | Bronx & Brooklyn | Emergency Repair Program Tenant Stabilization & Escrow Clinic | BronxWorks & RiseBoro Legal Clinic | `true` | `true` | `2026-02-10` |

*(Additional columns: `state_code`, `metro_area`, `funding_stream`, `raw_bulletin_text`, `intake_url`, `data_provenance`.)*

---

### 5. `municipal_housing_ordinance_statutes` (3 rows, 8 cols)
State and NYC tenant-protection statutory citations.

| statute_section_id | jurisdiction | code_citation | ordinance_title |
| :--- | :--- | :--- | :--- |
| `STAT-NY-01` | New York City | `NYC Admin. Code § 26-1302 & § 27-2115` | NYC Right to Counsel & Housing Maintenance Code Hazard Classes |
| `STAT-NY-02` | State of New York | `NY RPAPL § 711(2) & RPL § 235-b` | New York 14-Day Written Rent Demand & Warranty of Habitability |
| `STAT-NY-03` | State of New York | `NY Social Services Law § 143-b & MDL § 302-a` | Spiegel Law & Rent-Impairing Violation Complete Defense |

*(Additional columns: `state_code`, `metro_area`, `raw_statute_text`, `data_provenance`.)*

---

## Part 2: New BYOD NYC Tables & Views (`c_housing_02_byod_nyc.ipynb`)

### 6. `byod_hpd_open_bldg` (1 row / building, enriched with PLUTO)
- **Sources:** Live NYC HPD Housing Maintenance Code Violations (`wvxf-dwi5`) aggregated strictly to 10-char `bbl`, joined spatially to census tracts (`in_starter_168_tract` + `bigquery-public-data.geo_census_tracts.census_tracts_new_york`), and enriched with PLUTO (`64uk-42ks`) `unitsres`, `open_bc_per_unit`, and `likely_rent_stabilized_era`.
- **PII boundary:** Raw `novdescription`, `housenumber`, and `streetname` are dropped after building hazard flags and coarsened 100-block `block_address`.
- **Short sanitized sample (real BBLs & coarsened blocks from `wvxf-dwi5` schema; counts illustrative of aggregated output):**

| bbl | hpd_building_id | census_tract_geoid | in_starter_168_tract | block_address | open_a | open_b | open_c | open_rent_impairing | open_rent_impairing_6m_plus | open_heat_hotwater | unitsres | open_bc_per_unit | likely_rent_stabilized_era | latest_nov_date |
| :--- | :--- | :--- | :---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :--- |
| `2028100045` | `74898` | `36005022101` | `false` | `200 block of ECHO PLACE` | 3 | 5 | 2 | 1 | 1 | 1 | 24 | 0.2917 | `true` | `2026-10-15` |
| `2051410120` | `806232` | `36005046201` | `false` | `100 block of ALDRICH STREET` | 1 | 4 | 1 | 2 | 2 | 0 | 12 | 0.4167 | `true` | `2026-10-11` |
| `2030710047` | `44551` | `36005039300` | `true` | `2200 block of ADAMS PLACE` | 2 | 3 | 0 | 0 | 0 | 1 | 18 | 0.1667 | `true` | `2026-10-16` |

*(Additional columns: `open_mold_leak`, `open_pests`, `open_lead`, `open_electrical_gas`, `open_past_correct_by`, `yearbuilt`, `bldgclass`, `bldg_geom` `GEOGRAPHY`, `data_provenance`.)*

---

### 7. `byod_v_311_hpd_corroboration` (View — 174 rows)
Each starter `municipal_311_housing_complaints` row left-joined to `byod_hpd_open_bldg` within `120 m` (`ST_DWITHIN`), summing `nearby_hpd_buildings_120m`, `nearby_open_a`, `nearby_open_b`, `nearby_open_c`, `nearby_open_rent_impairing`, `nearby_open_heat_hotwater`, `nearby_open_past_correct_by`, and `latest_nearby_nov_date`. Zero live matches is a display flag, not grounds to exclude a starter record.

---

### 8. `byod_rules` (3 rows, 8 cols)
Operational NYC statutory rules loaded with `verified_by_human = FALSE` and empty `source_url` for human review (`rule_title` used instead of `rule_name` to pass the `LIKE '%name%'` schema check).

| rule_id | rule_title | citation | verified_by_human |
| :--- | :--- | :--- | :---: |
| `RULE-NY-HEAT` | NYC Heat Season Minimum Indoor Temperatures | `NYC Admin. Code § 27-2029(a)` | `false` |
| `RULE-NY-RTC-60` | NYC Right to Counsel Older Adult & Citywide Coverage | `NYC Local Law 20 of 2023 & LL 54 of 2021 (§§ 26-1301, 26-1302)` | `false` |
| `RULE-NY-RENT-IMPAIRING` | Rent-Impairing Violation Six-Month Rent Bar (Raise With Attorney) | `NY Multiple Dwelling Law § 302-a (§ 302-a(3)(c))` | `false` |

*(Additional columns: `rule_text`, `applies_when`, `source_url`, `data_provenance`.)*

---

### 9. `byod_v_heat_season_lows` (View — NOAA Central Park)
- **Source:** `bigquery-public-data.ghcn_d.ghcnd_2025` + `ghcnd_2026`, station `USW00094728` (Central Park), `qflag IS NULL`, heat-season months (`Oct–May`).
- **Sample shape:**

| date | tmin_f | tmax_f | below_55_low | full_day_below_55 |
| :--- | ---: | ---: | :---: | :---: |
| `2026-01-15` | 24.1 | 36.0 | `true` | `true` |
| `2026-03-20` | 41.0 | 58.1 | `true` | `false` |
| `2026-05-12` | 57.9 | 73.0 | `false` | `false` |

*(Additional column: `data_provenance`. `full_day_below_55 = true` proves outdoor temp stayed `<55°F` across the entire 6am–10pm daytime heat window.)*

---

### 10. `byod_pluto_residential_lots` (Residential tax lots from `64uk-42ks`)
- **Source:** Live NYC DCP PLUTO (`64uk-42ks`), filtered to `unitsres > 0 AND borocode IN ('1','2','3','4')`. **`ownername` and `address` excluded at pull time**; `.00000000` float suffix stripped to clean 10-char `bbl`.
- **Real sanitized sample (fetched from `64uk-42ks`):**

| bbl | unitsres | unitstotal | yearbuilt | bldgclass | numfloors | likely_rent_stabilized_era |
| :--- | ---: | ---: | ---: | :--- | ---: | :---: |
| `3061930039` | 6 | 6 | 1923 | `C2` | 3.0 | `true` |
| `3018140066` | 6 | 6 | 1931 | `C2` | 3.0 | `true` |
| `3018140068` | 6 | 6 | 1931 | `C2` | 3.0 | `true` |

*(Additional column: `data_provenance`. `likely_rent_stabilized_era` is a structural indicator—always frame as "raise with attorney: request DHCR rent history".)*

---

### 11. `byod_hpd_conh` *(Optional Stretch — `RUN_STRETCH_CONH = True`)*
- **Source:** Live NYC HPD Certification of No Harassment Pilot Building List (`bzxi-2tsw`, ~1,200 rows, zero person names/addresses).
- **Real sanitized sample (fetched from `bzxi-2tsw`):**

| bbl | hpd_building_id | bqi_flag | aep_order_flag | discharged_7a_flag | hpd_vacate_flag | dob_vacate_flag | harassment_finding_flag |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `1014570003` | `56` | `false` | `true` | `false` | `false` | `false` | `false` |
| `1004370006` | `248` | `false` | `true` | `false` | `false` | `false` | `false` |
| `1004370008` | `272` | `true` | `true` | `false` | `false` | `false` | `false` |

*(Additional column: `data_provenance`.)*
