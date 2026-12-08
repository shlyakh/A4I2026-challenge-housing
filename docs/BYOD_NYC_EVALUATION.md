# NYC Bring-Your-Own-Data (BYOD) Technical & Domain Evaluation

**Target Metro:** `New York` (`NY`, State FIPS `36`)  
**BigQuery Dataset:** `<project>.a4i_housing` (Location: `US`)  
**Evaluated Specification:** `ANTIGRAVITY_BYOD_NYC.md` against `A4I2026-challenge-housing` starter GeoParquet tables, `README.md`, `notebooks/c_housing_01_load_explore.ipynb`, NYC Open Data (`data.cityofnewyork.us`), and `bigquery-public-data`.  
**Sprint Budget Context:** 4.5 hours total across 4 lanes; Judging weights: Impact & Insight (`30`), Technical Execution (`30`), Rigor & Judgment (`25`), Craft & Communication (`15`), Bonus: Range (`+10`).

---

## 1. Executive Summary & Recommended Priority Order

`ANTIGRAVITY_BYOD_NYC.md` is an unusually disciplined, rubric-aligned BYOD plan: its PII guardrails, `audit_*` isolation, string-key rules, spatial tract joins, and evidentiary caveats directly target the **Rigor & Judgment (25 pts)** and **Bonus: Range (+10 pts)** rubric criteria without cannibalizing the required `AI.EMBED` + `VECTOR_SEARCH` core (**Technical Execution, 30 pts**).

However, auditing `ANTIGRAVITY_BYOD_NYC.md` directly against the actual `New York` rows in `data/*.parquet` and live Socrata/BigQuery schemas uncovered **nine critical data, schema, and legal gotchas**—including three that will silently break joins, drop ~72% of starter corroboration matches, or trip `tests/test_byod_hpd.py` if not patched before running Phase 1:

1. **Starter NYC "311" is already `wvxf-dwi5` (not NYC 311 `erm2-nwe9`), covering only 2 days and 38 of 168 tracts:** All `165` real NYC rows in `municipal_311_housing_complaints` have `agency_code = 'NYCHPD'`, `request_id` = `NYC-<violationid>`, `data_provenance` citing `wvxf-dwi5`, and `created_date` strictly in `{'2026-10-31': 50, '2026-11-01': 115}`. Crucially, **`130` of the `168` NYC starter tracts (`77.4%`) have zero real rows** in `municipal_311_housing_complaints`—making Phase 1 (`wvxf-dwi5`) essential to avoid empty block lookups across three-quarters of the metro.
2. **The 168-Tract Polygon vs. Bounding-Box Spatial Join Paradox (`119 / 165` real starter rows sit *outside* all 168 `tract_geom` polygons):** NYC has ~2,327 census tracts, while `acs_tract_housing_tenure` holds a **168-tract sample** (`42` each in Bronx, Brooklyn, Manhattan, Queens; `0` in Staten Island). In the starter pack, **`124` of `174` NYC 311 rows (`119` of `165` real rows, `72.1%`) have coordinates outside all 168 `tract_geom` polygons** (nearest-neighbor snapped up to `7,925 m` away so Section 12's FK check passes). Consequently, an `INNER JOIN` on `ST_CONTAINS(tract_geom, bldg_geom)` in Phase 1d discards ~92% of NYC buildings and causes Phase 1f (`byod_v_311_hpd_corroboration`) to miss ~72% of starter cases, whereas an unscoped `LEFT JOIN` leaves `census_tract_geoid IS NULL` on ~92% of rows.
3. **Self-Inflicted Schema Test Collision (`byod_rules.rule_name` vs. `LIKE '%name%'`):** Phase 1's check (line 60) asserts via `INFORMATION_SCHEMA` that *no BYOD table* has a column matching `%name%`, while Phase 2a (line 68) creates `byod_rules` with column `rule_name` (and Phase 1a pulls `streetname`). Running the test suite at Final Wiring will fail unless `rule_name` is renamed to `rule_title` (or explicitly allow-listed) and `streetname` is never persisted past raw staging.
4. **Phase 1b Date-Truncation vs. Phase 2a `MDL § 302-a` Six-Month Rule Conflict:** Citywide open HPD violations (`wvxf-dwi5`) total ~2.94M rows (~850k–900k issued/year). Advancing `inspectiondate` within the past 4–5 months to stay under `300,000` open rows across 4 boroughs **eliminates every open `rentimpairing = 'Y'` violation older than 6 months**, rendering `RULE-NY-RENT-IMPAIRING` (`MDL § 302-a`) untestable against live building data unless `rentimpairing = 'Y'` / `class = 'C'` or starter-tract buildings are preserved.
5. **Missing Join Keys & Coordinates Across Phases (`Notebook Section 13` & Phase 4 `hcir-3275`):**
   - Notebook Section 13's `complaints_embedded` DDL omits `latitude`, `longitude`, and `property_geom`, which breaks Phase 1e (`get_live_building_conditions` called after `find_block_evidence` using kept 311 coordinates).
   - `agent/` is intentionally empty (`agent/README.md` only); `find_block_evidence` and the root agent must be scaffolded first on branch `agent` before Phase 1e registration.
   - Phase 4's `hcir-3275` (HPD AEP) **has no `bbl`, `block`, `lot`, or `bin` column**—only `building_id` and `latitude`/`longitude`—while Phase 1a's `$select` omits `buildingid` from `wvxf-dwi5`.

### Recommended Execution Priority (4.5-Hour Sprint Budget)

| Priority | Workstream | Source | Est. Time | Rationale |
|---:|---|---|---:|---|
| **P0** | **Core Starter + Vector Search** (`complaints_embedded` *with* `latitude, longitude`, decoy post-filter, 4x-safe quarterly eviction CTE, Equity Audit) | Starter `.parquet` | 45 min | **100-pt base score foundation.** Bonus never rescues a broken core. |
| **P1** | **Phase 2: Deterministic Rules Engine (`byod_rules` + `agent/tools/rules.py`)** | Statutory / HHS FPL | 25 min | Zero network egress risk, pure Python + 3 SQL rows, unlocks `<72h` pre-hearing triage, LL 20/2023 age 60+ RTC, and NYC heat-season logic. |
| **P2** | **Phase 1: HPD Open Violations (`wvxf-dwi5`) + `bigquery-public-data.geo_census_tracts.census_tracts_new_york` fallback** | `data.cityofnewyork.us` + `bigquery-public-data` | 45 min | Fills the **130-tract (77.4%) blind spot** in NYC starter 311 data; adds Class C / rent-impairing / past-correct-by counts per building. |
| **P3** | **Phase 3: NOAA Central Park Daily Lows (`ghcn_d` `USW00094728`)** | `bigquery-public-data` | 15 min | Zero download, 10-line SQL view + Python tool; pairs directly with `check_heat_rule` for objective `<55°F` daytime / `62°F` nighttime corroboration. |
| **P4 (Add-On #1)** | **NEW — NYC PLUTO Residential Lot Denominators (`64uk-42ks`, excluding `ownername`)** | `data.cityofnewyork.us` | 20 min | **Highest-value missing dataset.** Supplies `unitsres` to normalize open violations per unit (fixing a 50x tower-vs-walkup bias) + pre-1974 `6+`-unit rent-stabilization structural proxy. |
| **P5 (Stretch)** | **Phase 4 Lite: CONH Pilot List (`bzxi-2tsw`) + AEP (`hcir-3275`) + Housing Litigations (`59kj-x8nc`)** | `data.cityofnewyork.us` | 25 min | Only if >=75 min remain before video cut. Add `bzxi-2tsw` (~1.2k rows, has BBL components + AEP/7A/Vacate/Harassment flags in one table). |
| **P6 (Stretch)** | **Phase 5: 311 `HEAT/HOT WATER` by Tract (`erm2-nwe9`) + `byod_v_silent_distress`** | `data.cityofnewyork.us` | 25 min | Note: `bigquery-public-data.new_york_311` is typically stale; starter data already supports a Section 11 Silent Distress query if clock is tight. |

---

## 2. Ground-Truth Audit: `ANTIGRAVITY_BYOD_NYC.md` vs. Repo & NYC Starter Data

All five starter GeoParquet files in `data/` were inspected programmatically for `metro_area == 'New York'`.

### 2.1 Measured NYC Starter Data Inventory

| Starter Table / Metric | `ANTIGRAVITY_BYOD_NYC.md` Assumption | Actual Measured NYC Starter Data | Impact / Required Adjustment |
|---|---|---|---|
| **`acs_tract_housing_tenure` rows** | `168` tracts (line 60: *"out of 168"*) | **`168` tracts** (`437,111` renter units; `110,368` / `25.25%` severely rent-burdened `50%+`) | Exact match on count—**but** `168` is only **~7.2% of NYC's ~2,327 tracts**! |
| **NYC Borough / County coverage** | *"covers most of four boroughs"* (line 30) | **4 counties, 42 tracts each:** Bronx (`36005`), Kings (`36047`), New York (`36061`), Queens (`36081`); **0 in Richmond (`36085`, Staten Island)** | Confirmed 4 boroughs in ACS/evictions, **except** 1 starter 311 row (`NYC-19350238`) has Staten Island coordinates! |
| **Combined Lat/Lon Bounding Box** | *"roughly lat 40.56 to 40.90, lon -74.09 to -73.74"* (line 30, padded `±0.01`) | Centroids + 311 points: lat `40.574108..40.893933`, lon `-74.082929..-73.747533` → **padded `±0.01`: lat `40.564108..40.903933`, lon `-74.092929..-73.737533`**. Exact `tract_geom` WKB bounds: lat `40.573198..40.880783`, lon `-74.025400..-73.741148` | Line 30's numbers match to 2 decimal places! Note that `-74.082929` comes from a single Staten Island outlier (`NYC-19350238`, `100 Block Avon Place`, assigned to Brooklyn tract `36047008500` `7,925 m` away), stretching the box across Upper NY Bay, northern Staten Island, and Jersey City/Bayonne (Socrata filters to NYC, but Staten Island rows will enter unless `boroid != '5'` or `boroid IN ('1','2','3','4')` is added). |
| **`municipal_311_housing_complaints` source & open/closed mix** | Treated as 311 complaints corroborated against HPD violations (lines 56, 58) | **`174` rows = `165` real Open Residential + `0` real Closed + `9` `DECOY-NEWY-01..09`** (`3` Commercial Open, `3` Closed - Abated, `3` Closed - No Violation). **All `165` real rows have `agency_code = 'NYCHPD'` and `data_provenance = '...wvxf-dwi5, 100-block redacted'`** (`NYC-19346102`..`NYC-19350538`)! | Starter NYC "311" **is already `wvxf-dwi5`**, not `erm2-nwe9` 311 calls. Frame Phase 1f (`byod_v_311_hpd_corroboration`) honestly as **live building-wide HPD expansion & status verification** (checking whether the single starter violation sits in a building with 1 vs. 45 open violations today), not cross-agency 311-vs-HPD corroboration. |
| **Starter 311 tract coverage & dates** | Implicitly assumed distributed across metro & recent timeline | Real rows cover **only `38` of `168` tracts** (`43` including decoys); **`130` starter tracts (`77.4%`) have 0 real rows**. All `165` real `created_date` values sit in **`2026-10-31` (`50`) and `2026-11-01` (`115`)**! | Huge narrative win for BYOD Phase 1 (solves a 77.4% tract blind spot). Watch out for **synthetic benchmark dates (`2026-10-31`/`2026-11-01`)** vs. real-world portal timestamps when comparing dates in prompts or SQL! |
| **Starter 311 point-in-polygon vs. `tract_geom`** | Ground Rule 5 assumes points fall inside `tract_geom` (`ST_CONTAINS`) | Only **`50` of `174` starter 311 points (`45` of `165` real, `27.3%`) actually lie inside ANY of the 168 `tract_geom` polygons**! `124` points (`119` real, `72.1%`) sit outside all 168 polygons (`57` real points are `>500 m` and `14` are `>1,000 m` from their assigned tract centroid). | **CRITICAL:** In Phase 1d, **do NOT use `INNER JOIN` on `ST_CONTAINS(starter.tract_geom, bldg_geom)`**—doing so drops ~92% of NYC buildings and breaks `byod_v_311_hpd_corroboration` for 72% of starter rows! Use `LEFT JOIN` to starter `tract_geom` + fallback `LEFT JOIN` to `bigquery-public-data.geo_census_tracts.census_tracts_new_york`. |
| **`block_address` format** | `house number floored to the hundred + ' block of ' + street name` (line 39, e.g. `'400 block of EAST 84 STREET'`) | Starter uses `'400 Block East 84 Street, New York, NY'` (clamping `<100` to `100 Block ...`, and leaving Queens hyphenated numbers like `'100 Block 53-109 63 Street, New York, NY'`). | Never join starter 311 to `byod_hpd_open_bldg` on `block_address` string equality—always join spatially (`ST_DWITHIN(..., 120)`), as Phase 1e/1f rightly specify. Also handle Queens hyphenated `housenumber` (`53-109`) so `53-109` does not become `'0 block of 63 STREET'` (or leak exact house numbers!). |
| **`rental_relief_program_bulletins`** | *"two programmes with `requires_open_habitability_case = TRUE`"* (line 89) | **Exact match (`4` NYC rows):** `BUL-NY-02` (Legal Aid LL 136 RTC & Class C Spiegel Defense, `TRUE`) & `BUL-NY-04` (BronxWorks/RiseBoro ERP Stabilization & Escrow, `TRUE`); `BUL-NY-01` (HRA One Shot Deal, `FALSE`) & `BUL-NY-03` (CityFHEPS Prevention, `FALSE`). All 4 cap income at `<=200% FPL`. | `next_step()` in Phase 2b aligns 100% with `BUL-NY-01..04`. Note `BUL-NY-04` has `service_region = 'Bronx & Brooklyn'`—a great detail for `rules.py` or agent routing! |
| **`municipal_housing_ordinance_statutes`** | Lists 3 starter NYC rows on line 66 | **Exact match (`3` NYC rows):** `STAT-NY-01` (`NYC Admin. Code § 26-1302 & § 27-2115`), `STAT-NY-02` (`NY RPAPL § 711(2) & RPL § 235-b`), `STAT-NY-03` (`NY Social Services Law § 143-b & MDL § 302-a`). | Confirmed exact match. Note `RULE-NY-RENT-IMPAIRING` in `byod_rules` adds the **6-month notice operational rule** under `MDL § 302-a` rather than duplicating `STAT-NY-03`'s summary—state this explicitly so judges see clean non-duplication. |
| **Repo `agent/` & `find_block_evidence`** | Line 56 says *"Register the tool on the root agent... call it after `find_block_evidence`"* | `agent/` contains **only `agent/README.md`**. Neither a root agent nor `find_block_evidence` exists yet; Notebook Section 13's `complaints_embedded` SQL also omits `latitude, longitude`! | Coordinate interface contract with Agent lane first, and include `latitude, longitude, property_geom` in `a4i_housing.complaints_embedded`. |

### 2.2 Additional Cross-Phase Technical Traps Discovered

1. **Schema Check Collision (`%name%` vs. `rule_name` and `streetname`):**
   - Phase 1 check (line 60): `` `INFORMATION_SCHEMA` proof that no BYOD table has a column named like `apartment`, `story`, `%name%`, or `novdescription` ``.
   - Phase 2a (line 68): creates `a4i_housing.byod_rules` with column **`rule_name`**, which matches `LOWER(column_name) LIKE '%name%'`!
   - **Fix:** Either rename `byod_rules.rule_name` → `byod_rules.rule_title` (ask user for approval under Ground Rule 7) or scope the test assertion in `tests/test_byod_hpd.py` so `byod_rules.rule_name` is explicitly recognized as a rule label rather than a person/entity name, while strictly banning `ownername`, `respondent`, `streetname`, `agent_name`, etc.
2. **One-Row-Per-Building Grain Trap in `byod_hpd_open_bldg` (Phase 1d):**
   - Grouping simultaneously by `(census_tract_geoid, bbl, block_address)` violates *"one row per building"* (`bbl` grain) whenever a corner or multi-building lot in `wvxf-dwi5` carries multiple `housenumber`/`streetname` strings (e.g., `400 EAST 84 STREET` vs. `1595 YORK AVENUE`), producing duplicate `bbl` rows that cause join fan-out in Phase 4 (`byod_hpd_aep` / `byod_hpd_litigation_bldg` keyed by `bbl`).
   - **Fix:** Deduplicate `byod_hpd_open_raw` on `violationid`, filter valid coordinates and 10-char `bbl`, aggregate **strictly at `GROUP BY bbl`** (computing `ST_CENTROID_AGG(ST_GEOGPOINT(longitude, latitude)) AS bldg_geom` and `ARRAY_AGG(block_address IGNORE NULLS ORDER BY inspectiondate DESC LIMIT 1)[SAFE_OFFSET(0)] AS block_address`), and *then* spatially join `bldg_geom` to `tract_geom` (picking `ORDER BY census_tract_geoid LIMIT 1` on exact boundary touches).
3. **Socrata CSV Multiline & Re-Run Glob Traps (`scripts/byod/pull_hpd_open.sh`, Phase 1c–1d):**
   - `novdescription` in `wvxf-dwi5` can contain embedded quotes and newlines. Counting lines with `wc -l` on `.csv` pages miscounts rows (risking an infinite `$offset` loop when a final page of 48,000 records spans >50,000 text lines), and `bq load` on CSV without `--allow_quoted_newlines` fails with parse errors.
   - Re-running `pull_hpd_open.sh` with a narrower date window without `rm -f "$HOME/byod_tmp"/hpd_open_*.csv` first will leave stale high-offset pages behind for `bq load "$HOME/byod_tmp"/hpd_open_*.csv`.
   - **Fix:** Clear `$HOME/byod_tmp/hpd_open_*` at script start; either pull `.json` (newline-delimited via `jq -c '.[]'`) or pass `--allow_quoted_newlines --skip_leading_rows=1` to `bq load` and count records via Python `csv.reader` rather than `wc -l`.

---

## 3. Phase-by-Phase Evaluation of Proposed Datasets (`ANTIGRAVITY_BYOD_NYC.md`)

### Phase 1: HPD Housing Maintenance Code Violations (`wvxf-dwi5`)
- **Verdict:** **MUST DO (P2 — Highest-Impact BYOD Table)** | **Est. Effort:** ~45 min
- **Live Schema Verification (`data.cityofnewyork.us/resource/wvxf-dwi5`):**
  - All 20 columns listed in Phase 1a (`violationid, boroid, block, lot, bbl, bin, housenumber, streetname, zip, class, inspectiondate, novissueddate, originalcorrectbydate, newcorrectbydate, currentstatus, violationstatus, rentimpairing, novdescription, latitude, longitude`) **exist with exact lowercase Socrata field names**.
  - **Recommended 1-column addition to Phase 1a `$select`:** Add **`buildingid`** (`STRING`, zero PII—just HPD's integer building key). Phase 4 (`hcir-3275` AEP) and HPD Vacate Orders (`tb8q-a3ar`) key buildings by `building_id` and **lack `bbl`**; capturing `ANY_VALUE(buildingid) AS hpd_building_id` on `byod_hpd_open_bldg` now costs zero extra bytes/time and makes Phase 4 trivial.
  - **Borough filter hygiene:** Because outlier `NYC-19350238` pushes `min(longitude)` to `-74.0929`, add `AND boroid IN ('1','2','3','4')` (or confirm whether Staten Island `boroid='5'` is desired) so the 300k row budget isn't spent on Staten Island parcels outside the 4 starter boroughs.
- **Volume & 6-Month `MDL § 302-a` Trade-off:**
  - Citywide `violationstatus = 'Open'` is ~2.94M rows (~850k–900k new violations/year). Within the 4-borough bounding box, `inspectiondate >= '2025-01-01T00:00:00'` will exceed `300,000` rows, triggering Phase 1b's rule to advance `inspectiondate`.
  - **Gotcha to flag to team lead at Phase 1b check:** Moving `inspectiondate` within `<6 months` of today removes older `rentimpairing = 'Y'` violations needed for `RULE-NY-RENT-IMPAIRING` (`MDL § 302-a` requires 6 months uncorrected after notice). **Option to propose to lead:** Either (a) keep Phase 1b strictly `<300,000` as written and add a second tiny server-filtered pull of `violationstatus='Open' AND rentimpairing='Y' AND inspectiondate >= '2024-01-01T00:00:00'` (~15k–35k rows), or (b) state the date-window limitation explicitly in `byod_hpd_open_bldg.data_provenance` and the brief caveat.
- **Queens Hyphenated `block_address` Coarsening Fix:**
  - In Queens (`boroid = '4'`), `housenumber` is hyphenated (`53-109` = 53rd Ave / Road block, lot house `109`). Extracting `^\d+` and flooring to 100 turns `53-109 63 STREET` into `'0 block of 63 STREET'`, while `<100` Manhattan/Brooklyn numbers (`22 FRONT`) also become `'0 block of FRONT'`. Use:
    - For hyphenated Queens numbers `^\d+-\d+`: coarsen the second segment (`53-00 block of 63 STREET`) so the exact house number `109` is redacted while preserving the real Queens block!
    - For standard numbers `^\d+`: `CAST(FLOOR(CAST(num AS INT64) / 100) * 100 AS STRING) || ' block of ' || streetname` (confirming whether `0 block of` or `100 block of` is preferred for `1..99`).

### Phase 2: Statutory & Triage Rules (`byod_rules` + `agent/tools/rules.py`)
- **Verdict:** **MUST DO FIRST AFTER P0 (P1 — Zero Egress Risk, Maximum Rigor)** | **Est. Effort:** ~25 min
- **Legal & Statutory Verification of the 3 Proposed Rules:**
  1. **`RULE-NY-HEAT`:** **100% accurate.** Codified at **NYC Administrative Code § 27-2029(a)** (Housing Maintenance Code): Heat season runs **October 1 through May 31**; between **6:00 AM and 10:00 PM**, when outdoor temperature falls **below 55°F**, indoor temperature must be **at least 68°F**; between **10:00 PM and 6:00 AM**, indoor temperature must be **at least 62°F** regardless of outdoor temperature. *(Hot water must also be >=120°F year-round under § 27-2031.)*
  2. **`RULE-NY-RTC-60`:** **Substantively accurate, with one citation nuance to record for human verification:**
     - **NYC Local Law 20 of 2023** (Council Int. No. 0673-A of 2022, effective July 2023) amended **NYC Admin. Code § 26-1301** (defining *"income-eligible individual"* to include any covered individual **60 years of age or older**, regardless of income, alongside households `<=200%` FPL) and added **§ 21-212** (older-adult housing support).
     - The second clause (*"the programme operates in every ZIP code"*) was enacted by **NYC Local Law 54 of 2021** (amending **NYC Admin. Code § 26-1302** to eliminate the 2017 ZIP-code phase-in ahead of schedule). Recommend citing `NYC Local Law 20 of 2023 & Local Law 54 of 2021 (NYC Admin. Code §§ 26-1301, 26-1302)` when human-verifying.
     - **Practical Housing Court caveat for brief memo:** While statutory RTC eligibility is citywide, Office of Civil Justice (OCJ) provider capacity shortages mean eligible tenants may need to request an adjournment on their first appearance to secure full representation—reinforcing `next_step()`'s `<72h` adjournment priority!
  3. **`RULE-NY-RENT-IMPAIRING`:** **100% accurate.** Under **NY Multiple Dwelling Law (MDL) § 302-a** (and HPD's list of rent-impairing violations under 28 RCNY § 25-191), if a designated rent-impairing violation remains uncorrected **six months** after HPD notice to the owner, no rent may be recovered for the period thereafter—provided the tenant raises the affirmative defense and **deposits the disputed rent into court** (`MDL § 302-a(3)(c)`!). Mentioning the **court rent-deposit requirement** inside `"raise with the attorney"` is an A+ domain insight for judges.
- **HHS Federal Poverty Guidelines Verification (48 Contiguous States & DC, for `check_right_to_counsel` `200% FPL`):**
  - **2026 HHS Poverty Guidelines** (published Jan 2026 pursuant to `42 U.S.C. § 9902(2)`): Base 1-person = **`$15,960`** (`200% FPL = $31,920`), plus **`$5,680`** per additional person (`+$11,360` at `200% FPL`; e.g., 4-person household `100% = $33,000`, `200% = $66,000`).
  - *(For reference, 2025 HHS figures were `$15,650` + `$5,500`/person).* Store in `agent/tools/fpl_2026.py` with `# VERIFY against https://aspe.hhs.gov/topics/poverty-economic-mobility/poverty-guidelines` per Phase 2b.
- **Boundary Edge-Case Note for `check_heat_rule`:**
  - Daytime window is `6 <= hour_local < 22` (`6am` inclusive to `10pm` exclusive), outdoor trigger is strictly `< 55.0` (`55.0°F` does *not* trigger the daytime rule), indoor minimum `>= 68.0°F`.
  - Nighttime window is `hour_local >= 22 or hour_local < 6` (`hour_local == 22` is nighttime; `hour_local == 6` is daytime), outdoor temperature is **not required** at night (`outdoor_temp_f = None` at `hour_local = 23` must NOT return `need_more_info` if `reported_indoor_temp_f` is provided!), indoor minimum `>= 62.0°F`.

### Phase 3: NOAA GHCN-Daily Central Park Overnight Lows (`bigquery-public-data.ghcn_d`)
- **Verdict:** **DO (P3 — Fast, Zero-Download, High Demo Polish)** | **Est. Effort:** ~15 min
- **Schema & Freshness Verification:**
  - `bigquery-public-data.ghcn_d.ghcnd_2026` (and `ghcnd_2025`): columns `id` (`'USW00094728'`), `date` (`DATE`), `element` (`'TMIN'`), `value` (`FLOAT64`/`INT64` in **tenths of °C**), `qflag` (`STRING` quality flag—filter `qflag IS NULL` so bad sensor flags are excluded!).
  - Conversion formula: `ROUND((value / 10.0) * 9.0 / 5.0 + 32.0, 1) AS tmin_f`.
  - **Known Quirks:**
    1. GHCN-D in BigQuery typically lags real-time by **2 to 7 days** (`MAX(date)` check in Phase 3 handles this gracefully).
    2. **Daily `TMIN` is a 24-hour minimum, not hourly:** Because night (`10pm–6am`) requires `>=62°F` indoor *regardless* of outdoor temperature, while day (`6am–10pm`) requires `>=68°F` indoor when outdoor `<55°F`, a daily `TMIN < 55°F` proves it fell below `55°F` during that calendar day (typically around 5–7am, straddling the 6am daytime boundary), whereas `TMAX < 55°F` (also in `ghcn_d` as `element = 'TMAX'`!) **mathematically guarantees** outdoor temperature stayed `<55°F` for the **entire 6am–10pm daytime window**! Including `tmax_f` alongside `tmin_f` in `byod_v_heat_season_lows` costs 1 SQL line and makes daytime `<55°F` corroboration airtight!
    3. **Calendar Skew Alert:** Starter NYC 311 rows carry `created_date` in `2026-10-31`..`2026-11-01`. Ensure `byod_v_heat_season_lows` unions `ghcnd_2025` and `ghcnd_2026` (`date >= '2025-10-01'`) so queries work seamlessly regardless of whether an intake test scenario references the `2025–2026` or `2026–2027` heat season.

### Phase 4 (Stretch): HPD AEP (`hcir-3275`) & Housing Litigations (`59kj-x8nc`)
- **Verdict:** **CONDITIONAL STRETCH (P5 — Only After P0–P4 Are Green)** | **Est. Effort:** ~25–30 min
- **Schema Traps Verified:**
  - **`hcir-3275` (Buildings Selected for AEP, ~4,400 rows):**
    - Columns: `building_id`, `boro`, `phn`, `street`, `street_address`, `total_units`, `aep_start_date`, `of_b_c_violations_at_start`, `current_status` (`'Active'` / `'Discharged'`), `discharge_date`, `aep_round`, `postcode`, `latitude`, `longitude`, `community_board`, `council_district`.
    - **CRITICAL TRAP:** `hcir-3275` **does NOT have a `bbl` column** (nor `block` or `lot`)! Line 110's instruction (*"Load to `byod_hpd_aep` ... keyed by `bbl`"*) **will fail** unless you join `hcir-3275.building_id = byod_hpd_open_bldg.hpd_building_id` (requires retaining `buildingid` in Phase 1a!) or spatially match via `latitude, longitude` / PLUTO.
  - **`59kj-x8nc` (HPD Housing Litigations, ~230k+ rows):**
    - Columns include `litigationid`, `buildingid`, `boroid`, `block`, `lot` (verify whether `bbl` is native or built from `boroid`+`block`+`lot`), `casetype`, `caseopendate`, `casestatus`, `openjudgement`, `findingofharassment`, `findingdate`, `penalty`, and **`respondent`**.
    - **PII Must-Drop:** Never select `respondent` at pull time (Ground Rule 2); filter server-side `caseopendate >= '2021-01-01T00:00:00'` so you pull ~40k–60k rows instead of all historical rows.

### Phase 5 (Stretch): 311 `HEAT/HOT WATER` by Tract (`erm2-nwe9` / `bigquery-public-data.new_york_311`)
- **Verdict:** **LOWEST PRIORITY STRETCH (P6 — Skip Unless Ahead of Schedule)** | **Est. Effort:** ~25–30 min
- **Technical & Strategic Assessment:**
  - `bigquery-public-data.new_york_311.311_service_requests` frequently suffers multi-month/multi-year ingestion freezes; expect the `MAX(created_date)` check to fall back to pulling Socrata `erm2-nwe9`.
  - **Volume Risk:** NYC logs **200,000 to 300,000+ `HEAT/HOT WATER` 311 requests per heat season** (`erm2-nwe9`), meaning a second 5-page Socrata pull + spatial join of ~250k points against `tract_geom`.
  - **Note on `byod_v_silent_distress`:** Notebook Section 11 (`c_housing_01_load_explore.ipynb` lines 775–809) **already ships a working Silent Distress query** using starter tables (`acs_tract_housing_tenure` + `court_eviction_filings` + `municipal_311_housing_complaints` + `audit_*` shares). Moreover, once Phase 1 (`wvxf-dwi5`) and PLUTO (`unitsres`) are loaded, comparing **high severe-rent-burden tracts with low 311/HPD complaint rates per 1,000 renter units** gives Story lane the exact deck insight without needing a second 250k-row Socrata download under time pressure.

---

## 4. Evaluation of Additional Candidate Datasets (Approved Sources Only)

Every candidate below was evaluated strictly against **Ground Rule 6** (approved sources **only**: `data.cityofnewyork.us` and `bigquery-public-data`; **zero** banned sources), **Ground Rule 2** (zero PII / unit numbers / owner or respondent names / court index numbers), **Ground Rule 3** (`audit_*` and demographic proxies excluded from scoring/prompts/tools), and **NYC Open Data Law (`NYC Admin. Code § 23-502`) / US Government Public Domain (`17 U.S.C. § 105`)** licensing rules.

### 4.1 Summary Matrix of Candidate Add-On Datasets

| Candidate Dataset | Source & ID | Key Value Added | Join Key & Grain | PII / Ground-Rule Risk | Est. Effort | Recommendation |
|---|---|---|---|---|---|---|
| **1. NYC PLUTO (Residential Lots)** | `data.cityofnewyork.us` (`64uk-42ks`) | **`unitsres` denominator** (open violations *per unit*), `yearbuilt` + `bldgclass` **rent-stabilization & Good Cause Eviction structural proxy**, commercial lot check | 10-char `bbl` STRING (1 row / tax lot; strip `.00000000` suffix!) | **Medium if raw → Zero when filtered:** MUST exclude `ownername` in `$select` (Ground Rule 2 + `%name%` check) | **20 min** | **INCLUDE (P4 — Top Add-On, Ahead of Phases 4 & 5)** |
| **2. BQ Public NY Census Tracts** | `bigquery-public-data.geo_census_tracts.census_tracts_new_york` | Resolves the **72% out-of-polygon starter 311 / 92% out-of-polygon NYC building** spatial join gap with `COALESCE(starter_geoid, pub_geoid)` + `in_starter_168_tract` | `geo_id` (11-char STRING) + `tract_geom` (`GEOGRAPHY`) | **Zero PII** (US Census TIGER public domain) | **5 min** (0 download) | **INCLUDE (In Phase 1d SQL)** |
| **3. HPD CONH Pilot Building List** | `data.cityofnewyork.us` (`bzxi-2tsw`) | Tiny (~1.2k rows) pre-joined distress powerhouse: **Building Qualification Index (`bqi`), AEP, 7A, HPD Vacate, DOB Vacate, Harassment Finding** in 1 table | 10-char `bbl` built from `borocode, block, lot` + `building_id` | **Very Low:** No owner/tenant names or units; drop `street_address` or coarsen to 100-block | **10 min** | **STRETCH (Ahead of or replacing `hcir-3275` in Phase 4)** |
| **4. HPD Speculation Watch List** | `data.cityofnewyork.us` (`adax-9mit`) | Flags rent-regulated multiple dwellings sold at predatory cap rates (LL 7 of 2018)—high legal-aid harassment/displacement signal | 10-char `bbl` STRING (~1k–2k rows) | **High if raw → Zero when filtered:** MUST exclude `grantee` & `grantor` (buyer/seller names) in `$select` | **10 min** | **STRETCH (Clean Phase 4 companion)** |
| **5. HPD Vacate Orders** | `data.cityofnewyork.us` (`tb8q-a3ar`) | Active partial/full vacate orders (`actual_rescind_date IS NULL`), unlocking immediate relocation grants (`BUL-NY-04`) & constructive eviction defenses | `building_id` + `latitude, longitude` (**no `bbl` column!**) | **Medium:** Exclude `house_number`/`street_name` uncoarsened; verify no apartment designators exist | **15 min** | **STRETCH (Only if `buildingid` kept in Phase 1a; `bzxi-2tsw` already has `hpd_vacate_order` boolean)** |
| **6. Census ACS 5-Yr Tract Supplements** | `bigquery-public-data.census_bureau_acs.censustract_2020_5yr` | **Older-adult (`65+`) share** (pairs with `RULE-NY-RTC-60` outreach) & **overcrowding (`occupants_per_room > 1.0`)**; LEP strictly for post-output Equity Audit | `geo_id` = `census_tract_geoid` (11-char STRING, 2020 vintage) | **Zero PII**, **HIGH Ground Rule 3 sensitivity** if LEP/nativity enters agent prompts or ranking! | **15 min** (0 download) | **SELECTIVE STRETCH (Deck/Equity Audit & Track 3 senior outreach only)** |
| **7. HPD Emergency Repair Program (OMO Charges)** | `data.cityofnewyork.us` (`mdbu-nr6n` / `fe33-253v`) | Shows city-funded emergency repairs billed to non-compliant landlords | Multi-table / order keys | Vendor/contractor name columns; complex grain | **35+ min** | **SKIP (Low ROI vs. `open_past_correct_by` + CONH)** |
| **8. DOB Safety / ECB Violations** | `data.cityofnewyork.us` (`3h2n-5cm9` / `6bgk-3dad`) | Structural, elevator, boiler, illegal conversion violations | `bin` / `boro+block+lot` | **High PII trap:** `respondent_name` in `6bgk-3dad`; millions of noisy construction rows | **45+ min** | **SKIP (`bzxi-2tsw` already provides `dob_vacate_order`)** |

---

### 4.2 Deep-Dive on Top Recommended Add-Ons

#### Add-On A: NYC PLUTO (`64uk-42ks`) — **Why It Should Be Promoted Ahead of Phases 4 & 5**
1. **Fixes a Severe Analytical Flaw in Raw Violation Counts (`unitsres`):**
   - In NYC, a 350-unit Manhattan elevator building with `14` open HPD violations (`0.04` open violations/unit) is structurally incomparable to a 6-unit Bronx walkup with `14` open Class B/C violations (`2.33` open violations/unit). Without `unitsres`, `byod_hpd_open_bldg` systematically over-ranks large buildings and under-ranks severely neglected 6–20 unit walkups. Adding `SAFE_DIVIDE(open_b + open_c, NULLIF(unitsres, 0)) AS open_bc_per_unit` directly demonstrates **Rigor & Judgment (25 pts)**.
2. **Unlocks Structural Rent-Stabilization & Good Cause Eviction Triage (`unitsres`, `yearbuilt`, `bldgclass`):**
   - Ground Rule 6 rightly bans `nycdb` scraped tax-bill rent-stabilization counts. Using official DCP PLUTO (`64uk-42ks`) with `unitsres >= 6 AND yearbuilt BETWEEN 1 AND 1973 AND NOT STARTS_WITH(bldgclass, 'R')` provides the authoritative public-domain structural indicator (`likely_rent_stabilized_era BOOL`, surfaced strictly as *"raise with attorney: request DHCR rent history"*). For post-1974 buildings, `unitsres` also informs NY's **Good Cause Eviction Law (RPL Art. 6-A)** portfolio/size screening.
3. **Exact Safe Socrata Pull Specification:**
   - Filter server-side: `unitsres > 0` + Phase 1 bounding box (~140k–220k compact rows, ~12 MB CSV, <10 seconds).
   - `$select=borocode,block,lot,bbl,unitsres,unitstotal,yearbuilt,bldgclass,numfloors` (**explicitly excluding `ownername` and `address`**).
   - Clean `bbl` in SQL via `COALESCE(REGEXP_EXTRACT(CAST(bbl AS STRING), r'^\d{10}'), CONCAT(CAST(borocode AS STRING), LPAD(CAST(block AS STRING), 5, '0'), LPAD(CAST(lot AS STRING), 4, '0')))` to strip Socrata's `.00000000` float formatting.

#### Add-On B: HPD CONH Pilot Building List (`bzxi-2tsw`) — **The 10-Minute Phase 4 Shortcut**
- Instead of wrestling with `hcir-3275`'s missing `bbl` column and `59kj-x8nc`'s `respondent` PII scrubbing under time pressure, `bzxi-2tsw` has ~1,200 rows total, constructs a clean 10-char `bbl` from `borocode`, `block`, `lot`, contains **zero person names**, and simultaneously flags `bqi` (Building Qualification Index distress), `aep_order`, `discharged_7a`, `hpd_vacate_order`, `dob_vacate_order`, and `harassment_finding`.

#### Add-On C: Census ACS (`bigquery-public-data.census_bureau_acs.censustract_2020_5yr`) — **Strict Responsible-AI Guardrail**
- **Use `censustract_2020_5yr` (NOT `2018_5yr`):** NYC starter tracts include 2020 Census split tracts (`36005021001`, `36005021002`, `36005026702`), which match `censustract_2020_5yr.geo_id` (`11` chars).
- **Do NOT duplicate starter columns** (`median_household_income`, `median_gross_rent`, `renter_hh_rent_30_to_49_pct_count`, `renter_hh_rent_50_pct_plus_count`, `poverty_rate`, `no_vehicle_rate`).
- **Keep LEP / Nativity strictly in the Post-Output Equity Audit (`Section 11` / Story Deck):** Never pass language/nativity shares into agent prompts, embeddings, or ranking formulas (honoring Ground Rule 3 and the challenge's Responsible-AI rules). In the deck's Equity Audit slide, pairing starter `audit_*` shares with ACS overcrowding or senior (`65+`) share explains *why* silent-distress tracts under-report to 311 and justifies multilingual mobile outreach under Local Law 20 of 2023 (`NYC Admin. Code § 26-1306(b)`).

### 4.3 Explicit Verification of Banned Sources (Ground Rule 6 — Do NOT Touch)

| Banned Source | Why It Must Remain Excluded |
|---|---|
| **`nycdb` dumps** | Third-party repackaged dumps outside official portals; mixes scraped rent-stabilization estimates and unredacted contact tables. |
| **Housing Data Coalition (HDC) OCA data** | Restricted court-docket eviction feeds with tenant/index PII sensitivities and custom data-sharing terms. |
| **Princeton Eviction Lab** | `CC BY-NC` / custom attribution restrictions, zero California coverage, and only ZIP-level NYC coverage (explicitly noted in `README.md` line 343). |
| **MTA GTFS & OpenStreetMap** | OSM carries **`ODbL` Share-Alike** (explicitly flagged as the #1 license trap in `README.md` line 384); MTA GTFS is out of scope per Ground Rule 6. |
| **HPD Registration Contacts (`tesw-yqqr`)** | Direct PII repository of individual owner, head officer, managing agent, and site manager names and business/home addresses. |
| **NYC Marshal Evictions (`6z8x-wfk4`)** | Docket/court index numbers, marshal names, and executed-warrant unit records violating Ground Rule 2. |

---

## 5. Concrete Pre-Execution Action Plan for Branch `data`

Before executing Phase 1a on branch `data`, align on and apply these **seven concrete pre-flight fixes**:

1. **Unblock Core Vector Search Coordinates First (Data + Agent Lanes, 10 min):**
   - When materializing `a4i_housing.complaints_embedded` from Notebook Section 13, **add `latitude, longitude, property_geom`** to the `SELECT` list so `find_block_evidence` can pass exact block coordinates to `get_live_building_conditions(lat, lon, radius_m=120)`.
   - Define the stub/contract for `find_block_evidence` with the Agent lane before wiring Phase 1e.

2. **Confirm Four Small Adjustments to `ANTIGRAVITY_BYOD_NYC.md` with Team Lead (Ground Rule 7):**
   - **Adjustment 1 (Schema check collision):** Rename `byod_rules.rule_name` → `byod_rules.rule_title` (or explicitly allow-list `byod_rules.rule_name` in `tests/test_byod_hpd.py` so `LIKE '%name%'` still catches `ownername`, `respondent`, and `streetname`).
   - **Adjustment 2 (Phase 1a `$select` + borough scope):** Include `buildingid` in `wvxf-dwi5` `$select` (stored as `hpd_building_id STRING` on `byod_hpd_open_bldg`, enabling `hcir-3275` AEP joins in Phase 4) and add `boroid IN ('1','2','3','4')` so the Staten Island coordinate outlier (`NYC-19350238`) doesn't spend the 300k row budget on Staten Island.
   - **Adjustment 3 (Phase 1b 6-month `MDL § 302-a` preservation):** When sizing `wvxf-dwi5`, check both the `<300,000` all-class date cutoff *and* the count of older `violationstatus='Open' AND rentimpairing='Y'` rows (`~15k–35k`), asking whether to include older `rentimpairing='Y'` rows so `RULE-NY-RENT-IMPAIRING` (6-month rule) works on live data.
   - **Adjustment 4 (Promote PLUTO `64uk-42ks` as Phase 3.5):** Approve pulling `borocode,block,lot,bbl,unitsres,unitstotal,yearbuilt,bldgclass,numfloors` (zero `ownername`!) to add `unitsres`, `open_bc_per_unit`, and `likely_rent_stabilized_era` to `byod_hpd_open_bldg`.

3. **Use the Dual-Layer Spatial Tract Join in Phase 1d (`sql/byod/01_hpd_open_bldg.sql`):**
   - Deduplicate `byod_hpd_open_raw` by `violationid`, build 10-char `bbl` via `COALESCE(REGEXP_EXTRACT(bbl, r'^\d{10}'), CONCAT(boroid, LPAD(block, 5, '0'), LPAD(lot, 4, '0')))`, aggregate to **one row per `bbl`** (`GROUP BY bbl`), and spatially assign `census_tract_geoid` via:
     - Primary `LEFT JOIN` to `a4i_housing.acs_tract_housing_tenure` (`ST_CONTAINS(starter.tract_geom, bldg_geom)`) → sets `in_starter_168_tract = TRUE`.
     - Fallback `LEFT JOIN` to `bigquery-public-data.geo_census_tracts.census_tracts_new_york` (`ST_CONTAINS(pub.tract_geom, bldg_geom)`) → `COALESCE(starter.census_tract_geoid, pub.geo_id) AS census_tract_geoid`.
   - Report **both** `COUNT(DISTINCT IF(in_starter_168_tract, census_tract_geoid, NULL))` (*out of 168*) and total NYC buildings preserved so Phase 1e (`get_live_building_conditions`) and Phase 1f (`byod_v_311_hpd_corroboration`) match **100% of starter 311 coordinates**—including the 119 real starter records outside the 168 polygons!

4. **Harden Socrata Paging & CSV Loading (`scripts/byod/pull_hpd_open.sh`):**
   - Start with `mkdir -p "$HOME/byod_tmp" && rm -f "$HOME/byod_tmp"/hpd_open_*.csv` for clean idempotency.
   - Pass `--allow_quoted_newlines --skip_leading_rows=1` to `bq load` with an explicit schema (`bbl:STRING,bin:STRING,zip:STRING,housenumber:STRING,boroid:STRING,block:STRING,lot:STRING,buildingid:STRING,...`), and count logical CSV records via Python `csv.reader` rather than `wc -l`.
   - Coarsen Queens hyphenated `housenumber` (`53-109` → `53-00 block of ...`) so exact Queens unit/house numbers never leak into `block_address`.

5. **Execute Phase 2 (`byod_rules` + `rules.py` + `fpl_2026.py`) & Phase 3 (`ghcn_d` `USW00094728` with `TMIN` + `TMAX`) Back-to-Back:**
   - Include `tests/test_rules.py` covering `unknown -> need_more_info`, boundary hours (`6`, `22`), boundary dates (`Oct 1`, `May 31`), nighttime `outdoor_temp_f = None` handling, `<72h` hearing adjacency, and `200% FPL` (`$31,920` for 1 person, `+$11,360`/person in 2026) vs. `any_tenant_60_plus = True` (LL 20 of 2023).

6. **Frame Provenance & Evidentiary Boundaries Explicitly for Judges (25-pt Rigor Score):**
   - State clearly in `docs/DATA_PROVENANCE.md`, `README.md`, and the pitch deck:
     1. Starter `acs_tract_housing_tenure` is **real ACS 5-Year data across 168 sampled NYC tracts** (`4` boroughs).
     2. Starter `court_eviction_filings` is **`[Modeled]`** (`4` quarters/tract, pre-aggregated to avoid 4x fan-out).
     3. Starter `municipal_311_housing_complaints` (`165` real + `9` `DECOY-*`) consists of **100-block redacted HPD `wvxf-dwi5` violations** covering only `38` of `168` tracts, which our BYOD `byod_hpd_open_bldg` + PLUTO `unitsres` pipeline expands across all `168` tracts while maintaining strict 100-block/building-level non-PII boundaries.
