# Task for Antigravity: NYC data add-ons (BYOD) for the housing navigator

You are working in our team repo (created from `A4I2026-challenge-housing`). Metro is **New York**, BigQuery dataset is `a4i_housing` in the **US** multi-region, and the starter tables are already loaded. Work through the phases **in order**. After each phase, run its check, print the result, commit on branch `data`, and **stop for my review** before starting the next phase.

> **Prerequisite check (Core Vector Search table):** When creating `a4i_housing.complaints_embedded` from Notebook Section 13, include `latitude, longitude, property_geom` in the `SELECT` list so `find_block_evidence` can pass the kept 311 coordinates directly to `get_live_building_conditions`.

## Ground rules (apply to every phase)

1. **Augment, never replace.** Do not alter or overwrite the five starter tables. Every new table is prefixed `byod_` and has a `data_provenance` STRING column.
2. **No PII.** Never select, store, or log `apartment`, `story`, owner/respondent/agent/grantor/grantee names, or court index numbers. Free-text HPD descriptions contain unit numbers: use them only to derive flags inside the load step, then drop them. Never persist raw address/street-name columns (`streetname`, `address`, `ownername`) past raw staging. No raw description may reach Gemini, embeddings, or the brief.
3. **`audit_*` columns stay out** of every query, prompt, embedding, and tool in this task.
4. **GEOIDs and BBLs are strings.** `census_tract_geoid` is 11 characters; BBL is 10 characters (boro 1 + block 5 + lot 4, zero-padded). Never cast either to an integer.
5. **Join to tracts spatially** (`ST_CONTAINS(tract_geom, point)`), never by HPD's own tract code. Because starter `acs_tract_housing_tenure` holds a 168-tract NYC sample (~7.2% of NYC tracts, and 119 of 165 real starter 311 points sit outside those 168 polygons), always `LEFT JOIN` starter `tract_geom` first (`in_starter_168_tract BOOL`) with a fallback `LEFT JOIN` to `bigquery-public-data.geo_census_tracts.census_tracts_new_york` (`COALESCE(starter.census_tract_geoid, pub.geo_id) AS census_tract_geoid`).
6. **Only these sources are approved.** NYC Open Data (data.cityofnewyork.us) and `bigquery-public-data`. Do not use nycdb dumps, Housing Data Coalition OCA data, Eviction Lab, MTA GTFS, OpenStreetMap, HPD Registration Contacts, or Marshal Evictions.
7. **Verify before you assume.** Column names below come from the portal and may differ; check the live header first and adapt. If a check fails, stop and tell me rather than working around it.
8. Put scripts in `scripts/byod/`, SQL in `sql/byod/`, tools in `agent/tools/`, tests in `tests/`. Every script must be re-runnable (`CREATE OR REPLACE`, `--replace`).
9. Append one entry per dataset to `docs/DATA_PROVENANCE.md`: source name, dataset ID and URL, retrieval date, licence basis, and the modifications we made.

---

## Phase 1: HPD open violations (do this first)

Source: NYC HPD *Housing Maintenance Code Violations*, dataset `wvxf-dwi5`. It has about 11.5M rows, so **never bulk-download it**; filter on the server. *(Note: starter NYC `municipal_311_housing_complaints` is also sourced from `wvxf-dwi5` across just two dates and 38 of 168 tracts; frame Phase 1 as live building-wide HPD expansion and status verification across all 168 tracts.)*

**1a. Preflight.**
- `curl -s 'https://data.cityofnewyork.us/resource/wvxf-dwi5.csv?$limit=1'` and print the header. If the request fails, the lab blocks egress: stop and tell me (I will download on a laptop and upload).
- Confirm these columns exist and note any renames: `violationid, buildingid, boroid, block, lot, bbl, bin, housenumber, streetname, zip, class, inspectiondate, novissueddate, originalcorrectbydate, newcorrectbydate, currentstatus, violationstatus, rentimpairing, novdescription, latitude, longitude`. (`buildingid` is kept as `hpd_building_id STRING` to join HPD tables like Phase 4 AEP `hcir-3275` that lack `bbl`.)
- Known quirks: `violationstatus` values are `Open` / `Close`; `housenumber` can be non-numeric (for example `22 FRONT`) or Queens-hyphenated (`53-109`); `latitude`, `longitude`, and `bbl` can be null on old rows. Build 10-char `bbl` via `COALESCE(REGEXP_EXTRACT(bbl, r'^\d{10}'), CONCAT(boroid, LPAD(block, 5, '0'), LPAD(lot, 4, '0')))`.
- Confirm `a4i_housing` is in location `US`.

**1b. Size the pull before pulling.**
- Bounding box: take min/max of `latitude`/`longitude` across **both** `acs_tract_housing_tenure` and `municipal_311_housing_complaints` (NYC rows), padded by 0.01 degrees (roughly lat 40.56 to 40.90, lon -74.09 to -73.74), **plus `boroid IN ('1','2','3','4')`** so the single Staten Island coordinate outlier (`NYC-19350238`) does not spend the row budget on Staten Island (`0` starter tracts).
- Run a `$select=count(*)` query with `violationstatus='Open'`, `boroid IN ('1','2','3','4')`, the bounding box, and `inspectiondate >= '2025-01-01T00:00:00'`. If the count is above 300,000, move the date forward until it is not.
- **6-month `MDL § 302-a` preservation:** If moving `inspectiondate` forward pushes the cutoff inside 6 months of today, also run a supplemental server-filtered pull for older open rent-impairing violations (`violationstatus='Open' AND rentimpairing='Y' AND boroid IN ('1','2','3','4') AND <bbox> AND inspectiondate >= '2024-01-01T00:00:00'`, ~15k–35k rows) so `RULE-NY-RENT-IMPAIRING` remains testable on live building data. Print the final counts and date windows; record both in the provenance entry.

**1c. Pull.** Write `scripts/byod/pull_hpd_open.sh`:
- Clear `$HOME/byod_tmp/hpd_open_*.csv` at script start so re-runs never leave stale pages behind.
- Same `$where` as 1b (plus the supplemental `rentimpairing='Y'` pull if triggered), `$select` limited to the columns in 1a (no `apartment`, no `story`), `$order=violationid`, `$limit=50000`, paging with `$offset` until a page returns fewer than 50,000 logical CSV records (count rows via Python `csv.reader`, never `wc -l`, because `novdescription` contains embedded newlines).
- Send `X-App-Token: $SODA_TOKEN` if the variable is set. Never commit the token.
- Write pages to `$HOME/byod_tmp/` (outside the repo, in `.gitignore` terms: do not commit data).

**1d. Load and aggregate.** `bq load --allow_quoted_newlines --skip_leading_rows=1` the pages into `a4i_housing.byod_hpd_open_raw` with an explicit schema where `violationid`, `buildingid`, `boroid`, `block`, `lot`, `bbl`, `bin`, `zip`, `housenumber` are STRING. Deduplicate on `violationid` and create `a4i_housing.byod_hpd_open_bldg`, strictly **one row per building (`GROUP BY bbl`)**:
- keys: `bbl` (10-char STRING), `hpd_building_id` (`ANY_VALUE(buildingid)` STRING), `census_tract_geoid` (11-char STRING via dual spatial join: `LEFT JOIN` starter `tract_geom` setting `in_starter_168_tract BOOL`, fallback `LEFT JOIN` `bigquery-public-data.geo_census_tracts.census_tracts_new_york`), `block_address` (latest/mode coarsened block: for Queens hyphenated `^\d+-\d+` coarsen second segment to `53-00 block of <street>`; for standard `^\d+` floor to hundred + `' block of '` + street; null when house number has no leading digits; never persist `streetname`)
- counts: `open_a`, `open_b`, `open_c`, `open_rent_impairing` (`rentimpairing = 'Y'`), `open_rent_impairing_6m_plus` (`rentimpairing = 'Y'` and `novissueddate` >= 6 months ago), `open_heat_hotwater` (description matches `HEAT|HOT WATER`), `open_mold_leak`, `open_pests`, `open_lead`, `open_electrical_gas`, `open_past_correct_by` (correct-by date earlier than today; prefer `newcorrectbydate`, fall back to `originalcorrectbydate`)
- `latest_nov_date`, `bldg_geom` (`ST_CENTROID_AGG` of the building's violation points), `data_provenance`
- Rows with null coordinates or invalid `bbl` are dropped; print how many.
- **Then `DROP TABLE a4i_housing.byod_hpd_open_raw`.**

**1e. Tool.** `agent/tools/live_building_conditions.py`:

```python
def get_live_building_conditions(lat: float, lon: float, radius_m: int = 120) -> dict:
    """Open HPD Housing Maintenance Code violations near a 100-block.
    Returns building rows within radius_m plus block totals by class and hazard flag,
    the retrieval date, and the caveat string below. Aggregated: no units, no names."""
```

- Parameterized query using `ST_DWITHIN(bldg_geom, ST_GEOGPOINT(@lon, @lat), @radius_m)`.
- Always include in the return value: `"evidence_boundary": "Building and block-level public record. It does not prove conditions inside this tenant's unit and is not the tenant's own open case."`
- Register the tool on the root agent. Add to the system prompt: call it after `find_block_evidence`, using the coordinates of the kept 311 records or of the tenant's block; report counts and dates only; never treat a result as `tenant_has_own_open_case = true`.

**1f. Corroboration view.** `a4i_housing.byod_v_311_hpd_corroboration`: each starter 311 record left-joined to HPD buildings within 120 m of `property_geom`, with summed open counts. A starter record with zero live HPD matches is a flag to display, not grounds to exclude it.

**Checks for Phase 1 (print all):** row count of `byod_hpd_open_bldg`; number of distinct starter tracts covered (`in_starter_168_tract = TRUE`) out of 168 plus total NYC tracts covered; `INFORMATION_SCHEMA` proof that no BYOD table has a column named like `apartment`, `story`, `%name%`, or `novdescription`; confirmation the raw table is gone; one sample tool call. Add `tests/test_byod_hpd.py` covering the schema check, `bbl` uniqueness, and the string types of `bbl` and `census_tract_geoid`.

---

## Phase 2: Rules (no download)

The starter statutes table already holds three NYC rows: `RPAPL § 711(2) & RPL § 235-b`, `NYC Admin. Code § 26-1302 & § 27-2115` (Right to Counsel at or below 200% FPL, Class C 24 hours, Class B 30 days), and `Social Services Law § 143-b & MDL § 302-a`. Do not duplicate or edit them.

**2a.** Create `a4i_housing.byod_rules` with columns `rule_id, rule_title, citation, rule_text, applies_when, source_url, verified_by_human BOOL, data_provenance` *(using `rule_title` rather than `rule_name` so every BYOD table cleanly passes the `INFORMATION_SCHEMA` `LIKE '%name%'` check)*. Insert these three rows with `verified_by_human = FALSE` and leave `source_url` empty for me to fill:

| rule_id | rule | citation to verify |
|---|---|---|
| `RULE-NY-HEAT` | Heat season is October 1 to May 31. From 6am to 10pm, if it is below 55°F outside, inside must be at least 68°F. From 10pm to 6am, inside must be at least 62°F regardless of outside temperature. | NYC Admin. Code § 27-2029(a) (HPD heat and hot water rules) |
| `RULE-NY-RTC-60` | Right to Counsel also covers tenants aged 60 or older regardless of income; the programme operates in every ZIP code. | NYC Local Law 20 of 2023 & Local Law 54 of 2021 (NYC Admin. Code §§ 26-1301, 26-1302) |
| `RULE-NY-RENT-IMPAIRING` | A rent-impairing violation left uncorrected for six months after notice can bar recovery of rent (requires court rent deposit under MDL § 302-a(3)(c)); treat as "raise with the attorney", never as a conclusion. | MDL § 302-a |

**2b.** `agent/tools/rules.py`, pure Python, no LLM inside:

```python
def check_right_to_counsel(household_size: int | None, annual_income_usd: float | None,
                           any_tenant_60_plus: bool | None) -> dict
def check_heat_rule(event_date: str, hour_local: int, outdoor_temp_f: float | None,
                    reported_indoor_temp_f: float | None) -> dict
def next_step(hours_to_hearing: int | None, tenant_has_own_open_case: bool,
              block_has_open_class_c: bool) -> dict
```

- Each returns `{result, reasons[], rule_ids[], missing_facts[]}`. Unknown inputs produce `result = "need_more_info"` and a question for the paralegal, never a guess. *(Note: `check_heat_rule` at night, `hour_local >= 22 or hour_local < 6`, does not require `outdoor_temp_f` when `reported_indoor_temp_f` is known.)*
- `check_right_to_counsel`: load 2026 HHS federal poverty guideline figures (`$15,960` for 1 person + `$5,680` per additional person; `200% FPL = $31,920` + `$11,360`/person) from `agent/tools/fpl_2026.py` with a `# VERIFY` comment; do not invent numbers. If you cannot confirm the current figures from an official source, leave the table empty and have the function return `need_more_info`.
- `next_step`: under 72 hours to hearing puts counsel contact and an adjournment request first; no tenant-owned open case puts "file an HPD complaint for the unit" as the action that unlocks the two programmes with `requires_open_habitability_case = TRUE`.
- Income and age are used in the turn only. Do not write them to any table or log.

**Checks:** unit tests in `tests/test_rules.py` for each function, including the unknown-input path, nighttime `outdoor_temp_f = None`, and the boundary hours (6, 22) and dates (Oct 1, May 31).

---

## Phase 3: Overnight lows from NOAA (no download)

- Source: `bigquery-public-data.ghcn_d.ghcnd_2026` unioned with `ghcnd_2025` (`date >= '2025-10-01'`), station `USW00094728` (Central Park), `element IN ('TMIN', 'TMAX')`, `qflag IS NULL`. Values are tenths of °C; convert to °F. First print `MAX(date)` so we know how fresh it is.
- Create `a4i_housing.byod_v_heat_season_lows` (`date`, `tmin_f`, `tmax_f`, `data_provenance`) for heat-season dates (`EXTRACT(MONTH FROM date) IN (10, 11, 12, 1, 2, 3, 4, 5)`). Note that `tmax_f < 55.0` proves outdoor temperature stayed below 55°F across the entire 6am–10pm daytime window.
- Tool `get_overnight_lows(start_date, end_date) -> dict`, returning daily `tmin_f` / `tmax_f`, the count of days with `tmin_f < 55°F`, and the count of full days with `tmax_f < 55°F`. Feed its output to `check_heat_rule`.
- Brief wording must be: outdoor low/high + what the rule required + open heat violations on the block. It must not claim the tenant's unit was below the threshold.

**Check:** the view returns rows through at least the past week, or you report the lag.

---

## Phase 3.5: NYC PLUTO residential lot denominators (`64uk-42ks`)

Source: NYC DCP *Primary Land Use Tax Lot Output (PLUTO)*, dataset `64uk-42ks` on `data.cityofnewyork.us`. Normalizes raw HPD violation counts by residential unit count (`unitsres`) so large towers do not drown out severely neglected small walkups, and adds a public-domain structural rent-stabilization era indicator.

- **Preflight & Pull (`scripts/byod/pull_pluto_residential.sh`):** Check header first. Filter server-side to `unitsres > 0`, `borocode IN ('1','2','3','4')`, and the Phase 1 bounding box (~140k–220k rows). Select **only** `borocode, block, lot, bbl, unitsres, unitstotal, yearbuilt, bldgclass, numfloors` (**never select `ownername` or `address`**).
- **Load & Clean:** Load into raw staging, clean 10-char `bbl` STRING via `COALESCE(REGEXP_EXTRACT(CAST(bbl AS STRING), r'^\d{10}'), CONCAT(CAST(borocode AS STRING), LPAD(CAST(block AS STRING), 5, '0'), LPAD(CAST(lot AS STRING), 4, '0')))` (stripping Socrata's `.00000000` float suffix), create `a4i_housing.byod_pluto_residential_lots` (`bbl`, `unitsres`, `unitstotal`, `yearbuilt`, `bldgclass`, `numfloors`, `likely_rent_stabilized_era` BOOL where `unitsres >= 6 AND yearbuilt BETWEEN 1 AND 1973 AND NOT STARTS_WITH(bldgclass, 'R')`, `data_provenance`), and drop any raw table.
- **Enrich Phase 1:** Join `byod_pluto_residential_lots` onto `byod_hpd_open_bldg` (and expose in `get_live_building_conditions`) to add `unitsres`, `open_bc_per_unit` (`SAFE_DIVIDE(open_b + open_c, NULLIF(unitsres, 0))`), and `likely_rent_stabilized_era` (always framed as `"raise with the attorney: request DHCR rent history"`, never as a legal conclusion).

**Check:** row count of `byod_pluto_residential_lots`, match rate against `byod_hpd_open_bldg`, and `INFORMATION_SCHEMA` proof that `ownername` is absent.

---

## Phase 4 (stretch; ask me before starting): building enforcement flags

- Prefer HPD *Certification of No Harassment (CONH) Pilot Building List* (`bzxi-2tsw`, ~1,200 rows, clean 10-char `bbl` from `borocode, block, lot`, zero person names, carrying `bqi`, `aep_order`, `discharged_7a`, `hpd_vacate_order`, `dob_vacate_order`, `harassment_finding`), alongside HPD *Buildings Selected for the Alternative Enforcement Program* (`hcir-3275`, ~4,400 rows — **note: `hcir-3275` has no `bbl` column; bridge via `building_id = byod_hpd_open_bldg.hpd_building_id`**) and HPD *Housing Litigations* (`59kj-x8nc`). Check headers first.
- Load to `byod_hpd_conh` / `byod_hpd_aep` and `byod_hpd_litigation_bldg`, keyed by `bbl`. **Drop `respondent` and every name/uncoarsened address column at pull time.** Litigation output is counts by case type and status for the last five years plus a harassment-finding boolean.
- Extend `get_live_building_conditions` with `in_conh_pilot`, `in_aep`, and `hpd_cases_5y`. Output never names a landlord.

## Phase 5 (stretch; ask me before starting): heat complaints by tract

- First check `SELECT MAX(created_date) FROM bigquery-public-data.new_york_311.311_service_requests`. Use it only if it is current to this month; otherwise pull `erm2-nwe9` from the portal with `complaint_type = 'HEAT/HOT WATER'`, the Phase 1 bounding box, and `created_date >= '2026-10-01'`, selecting no free-text columns.
- Aggregate to `byod_heat_complaints_tract` (complaints this heat season per tract, per 1,000 renter units).
- Add `byod_v_silent_distress`: tracts in the top quartile of severe rent burden and the bottom quartile of complaints per 1,000 renter units. This is an analysis view for the deck; it is not a ranking input for the agent.

---

## Final wiring (after the last phase I approve)

- Add to the brief schema: `live_building_conditions`, `heat_rule_check`, `right_to_counsel_check`, `next_step`, each with its `rule_ids` and provenance line.
- Add an eval case asserting the brief contains no `DECOY-` ID, no unit number pattern (`APT`, `#\d`), and the evidence-boundary sentence.
- Update `README.md` with a "BYOD" section listing what we added, what we deliberately excluded and why, and the Phase 1 date window.
- Print a summary: tables created, row counts, tests passed, and every item still marked `VERIFY` or `verified_by_human = FALSE`.
