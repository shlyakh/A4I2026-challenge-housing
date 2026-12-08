# data_nyc_byod/

Pre-aggregated, PII-free NYC BYOD GeoParquet files built locally via [`scripts/byod/build_nyc_byod_parquet.py`](../scripts/byod/build_nyc_byod_parquet.py) and loaded directly into BigQuery (`a4i_housing`) by [`notebooks/c_housing_02_byod_bq_embed.ipynb`](../notebooks/c_housing_02_byod_bq_embed.ipynb).

**Retrieval date:** `2026-12-08` · **Coverage:** All 5 NYC boroughs (`boroid IN ('1','2','3','4','5')` — Manhattan, Bronx, Brooklyn, Queens, Staten Island).

| File | Rows | Size | Source & Modifications |
| :--- | ---: | ---: | :--- |
| `byod_hpd_open_bldg.parquet` | 80,063 | 3.59 MB | NYC Open Data `wvxf-dwi5` (`violationstatus='Open'`, `inspectiondate >= 2026-09-01` + supplemental `rentimpairing='Y'` since `2024-01-01`, all 5 boroughs); aggregated strictly to 10-char `bbl` with WKB `bldg_geom`, 100-block coarsened `block_address`, and zero `apartment`/`story`/`streetname`/`novdescription` fields. |
| `byod_pluto_residential_lots.parquet` | 171,814 | 1.04 MB | NYC DCP PLUTO `64uk-42ks` (`unitsres >= 3` NYC Multiple Dwelling multifamily lots, all 5 boroughs `borocode IN ('1'..'5')`), 10-char `bbl`, `ownername` and `address` excluded at pull time. |
| `byod_hpd_conh.parquet` | 1,576 | 18.9 KB | NYC HPD CONH Pilot Building List `bzxi-2tsw`, 10-char `bbl` + 6 enforcement boolean flags (`bqi`, `aep_order`, `discharged_7a`, `hpd_vacate`, `dob_vacate`, `harassment_finding`), zero names/addresses. |
| `byod_rules.parquet` | 3 | 5.0 KB | Curated NYC operational rules (`RULE-NY-HEAT`, `RULE-NY-RTC-60`, `RULE-NY-RENT-IMPAIRING`) using `rule_title` and `verified_by_human = false` for human review. |
| `byod_nyc_nta_2020.parquet` | 262 | 1.47 MB | NYC DCP 2020 Neighborhood Tabulation Areas (`9nt8-h7nd`) with Community Districts (`cdta2020`/`cdta_label`), `nta_label`, and GeoJSON polygons (`nta_geom_geojson`); zero PII or `%name%` columns. |
| **Total** | **253,718** | **6.12 MB** | All files verified: zero forbidden PII/`audit_*` columns, 10-char `STRING` `bbl`, unique `bbl` grain, `data_provenance` present. |
