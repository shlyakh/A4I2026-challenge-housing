# Task for Antigravity: NYC data add-ons (BYOD) for the housing navigator

You are working in our team repo (created from `A4I2026-challenge-housing`). Metro is **New York**, BigQuery dataset is `a4i_housing` in the **US** multi-region, and the starter tables are already loaded. Work through the phases **in order**. After each phase, run its check, print the result, commit on branch `data`, and **stop for my review** before starting the next phase.

## Ground rules (apply to every phase)

1. **Augment, never replace.** Do not alter or overwrite the five starter tables. Every new table is prefixed `byod_` and has a `data_provenance` STRING column.
2. **No PII.** Never select, store, or log `apartment`, `story`, owner/respondent/agent names, or court index numbers. Free-text HPD descriptions contain unit numbers: use them only to derive flags inside the load step, then drop them. No raw description may reach Gemini, embeddings, or the brief.
3. **`audit_*` columns stay out** of every query, prompt, embedding, and tool in this task.
4. **GEOIDs and BBLs are strings.** `census_tract_geoid` is 11 characters; BBL is 10 characters (boro 1 + block 5 + lot 4, zero-padded). Never cast either to an integer.
5. **Join to tracts spatially** (`ST_CONTAINS(tract_geom, point)`), never by HPD's own tract code.
6. **Only these sources are approved.** NYC Open Data (data.cityofnewyork.us) and `bigquery-public-data`. Do not use nycdb dumps, Housing Data Coalition OCA data, Eviction Lab, MTA GTFS, OpenStreetMap, HPD Registration Contacts, or Marshal Evictions.
7. **Verify before you assume.** Column names below come from the portal and may differ; check the live header first and adapt. If a check fails, stop and tell me rather than working around it.
8. Put scripts in `scripts/byod/`, SQL in `sql/byod/`, tools in `agent/tools/`, tests in `tests/`. Every script must be re-runnable (`CREATE OR REPLACE`, `--replace`).
9. Append one entry per dataset to `docs/DATA_PROVENANCE.md`: source name, dataset ID and URL, retrieval date, licence basis, and the modifications we made.

---

## Phase 1: HPD open violations (do this first)

Source: NYC HPD *Housing Maintenance Code Violations*, dataset `wvxf-dwi5`. It has about 11.5M rows, so **never bulk-download it**; filter on the server.

**1a. Preflight.**
- `curl -s 'https://data.cityofnewyork.us/resource/wvxf-dwi5.csv?$limit=1'` and print the header. If the request fails, the lab blocks egress: stop and tell me (I will download on a laptop and upload).
- Confirm these columns exist and note any renames: `violationid, boroid, block, lot, bbl, bin, housenumber, streetname, zip, class, inspectiondate, novissueddate, originalcorrectbydate, newcorrectbydate, currentstatus, violationstatus, rentimpairing, novdescription, latitude, longitude`.
- Known quirks: `violationstatus` values are `Open` / `Close`; `housenumber` can be non-numeric (for example `22 FRONT`); `latitude`, `longitude`, and `bbl` can be null on old rows. If `bbl` is missing, build it from `boroid`, `block`, `lot`.
- Confirm `a4i_housing` is in location `US`.

**1b. Size the pull before pulling.**
- Bounding box: take min/max of `latitude`/`longitude` across **both** `acs_tract_housing_tenure` and `municipal_311_housing_complaints` (NYC rows), padded by 0.01 degrees. Expect roughly lat 40.56 to 40.90, lon -74.09 to -73.74. This covers most of four boroughs, so the open-violation count will be large.
- Run a `$select=count(*)` query with `violationstatus='Open'`, the bounding box, and `inspectiondate >= '2025-01-01T00:00:00'`. If the count is above 300,000, move the date forward until it is not. Print the final count and the date window; record both in the provenance entry.

**1c. Pull.** Write `scripts/byod/pull_hpd_open.sh`:
- Same `$where` as 1b, `$select` limited to the columns in 1a (no `apartment`, no `story`), `$order=violationid`, `$limit=50000`, paging with `$offset` until a page returns fewer than 50,000 rows.
- Send `X-App-Token: $SODA_TOKEN` if the variable is set. Never commit the token.
- Write pages to `$HOME/byod_tmp/` (outside the repo, in `.gitignore` terms: do not commit data).

**1d. Load and aggregate.** `bq load` the pages into `a4i_housing.byod_hpd_open_raw` with an explicit schema where `bbl`, `bin`, `zip`, `housenumber` are STRING. Then create `a4i_housing.byod_hpd_open_bldg`, one row per building:
- keys: `census_tract_geoid` (spatial join to `tract_geom`), `bbl`, `block_address` (house number floored to the hundred + `' block of '` + street name; null when the house number has no leading digits)
- counts: `open_a`, `open_b`, `open_c`, `open_rent_impairing` (`rentimpairing = 'Y'`), `open_heat_hotwater` (description matches `HEAT|HOT WATER`), `open_mold_leak`, `open_pests`, `open_lead`, `open_electrical_gas`, `open_past_correct_by` (correct-by date earlier than today; prefer `newcorrectbydate`, fall back to `originalcorrectbydate`)
- `latest_nov_date`, `bldg_geom` (centroid of the points), `data_provenance`
- Rows with null coordinates are dropped; print how many.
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

**Checks for Phase 1 (print all):** row count of `byod_hpd_open_bldg`; number of distinct tracts covered out of 168; `INFORMATION_SCHEMA` proof that no BYOD table has a column named like `apartment`, `story`, `%name%`, or `novdescription`; confirmation the raw table is gone; one sample tool call. Add `tests/test_byod_hpd.py` covering the schema check and the string types of `bbl` and `census_tract_geoid`.

---

## Phase 2: Rules (no download)

The starter statutes table already holds three NYC rows: `RPAPL § 711(2) & RPL § 235-b`, `NYC Admin. Code § 26-1302 & § 27-2115` (Right to Counsel at or below 200% FPL, Class C 24 hours, Class B 30 days), and `Social Services Law § 143-b & MDL § 302-a`. Do not duplicate or edit them.

**2a.** Create `a4i_housing.byod_rules` with columns `rule_id, rule_name, citation, rule_text, applies_when, source_url, verified_by_human BOOL, data_provenance`. Insert these three rows with `verified_by_human = FALSE` and leave `source_url` empty for me to fill:

| rule_id | rule | citation to verify |
|---|---|---|
| `RULE-NY-HEAT` | Heat season is October 1 to May 31. From 6am to 10pm, if it is below 55°F outside, inside must be at least 68°F. From 10pm to 6am, inside must be at least 62°F regardless of outside temperature. | NYC Housing Maintenance Code (HPD heat and hot water rules) |
| `RULE-NY-RTC-60` | Right to Counsel also covers tenants aged 60 or older regardless of income; the programme operates in every ZIP code. | NYC Local Law 20 of 2023 |
| `RULE-NY-RENT-IMPAIRING` | A rent-impairing violation left uncorrected for six months after notice can bar recovery of rent; treat as "raise with the attorney", never as a conclusion. | MDL § 302-a |

**2b.** `agent/tools/rules.py`, pure Python, no LLM inside:

```python
def check_right_to_counsel(household_size: int | None, annual_income_usd: float | None,
                           any_tenant_60_plus: bool | None) -> dict
def check_heat_rule(event_date: str, hour_local: int, outdoor_temp_f: float | None,
                    reported_indoor_temp_f: float | None) -> dict
def next_step(hours_to_hearing: int | None, tenant_has_own_open_case: bool,
              block_has_open_class_c: bool) -> dict
```

- Each returns `{result, reasons[], rule_ids[], missing_facts[]}`. Unknown inputs produce `result = "need_more_info"` and a question for the paralegal, never a guess.
- `check_right_to_counsel`: load federal poverty guideline figures from a small constants file with the year in its name and a `# VERIFY` comment; do not invent numbers. If you cannot confirm the current figures from an official source, leave the table empty and have the function return `need_more_info`.
- `next_step`: under 72 hours to hearing puts counsel contact and an adjournment request first; no tenant-owned open case puts "file an HPD complaint for the unit" as the action that unlocks the two programmes with `requires_open_habitability_case = TRUE`.
- Income and age are used in the turn only. Do not write them to any table or log.

**Checks:** unit tests in `tests/test_rules.py` for each function, including the unknown-input path and the boundary hours (6, 22) and dates (Oct 1, May 31).

---

## Phase 3: Overnight lows from NOAA (no download)

- Source: `bigquery-public-data.ghcn_d.ghcnd_2026` (and `ghcnd_2025` if needed), station `USW00094728` (Central Park), `element = 'TMIN'`. Values are tenths of °C; convert to °F. First print `MAX(date)` so we know how fresh it is.
- Create `a4i_housing.byod_v_heat_season_lows` (date, `tmin_f`) for the current heat season.
- Tool `get_overnight_lows(start_date, end_date) -> dict`, returning the lows and the count of nights below 55°F. Feed its output to `check_heat_rule`.
- Brief wording must be: outdoor low + what the rule required + open heat violations on the block. It must not claim the tenant's unit was below the threshold.

**Check:** the view returns rows through at least the past week, or you report the lag.

---

## Phase 4 (stretch; ask me before starting): building enforcement flags

- HPD *Buildings Selected for the Alternative Enforcement Program* (`hcir-3275`, about 4,400 rows) and HPD *Housing Litigations* (`59kj-x8nc`). Check headers first.
- Load to `byod_hpd_aep` and `byod_hpd_litigation_bldg`, keyed by `bbl`. **Drop `respondent` and every name column at pull time.** Litigation output is counts by case type and status for the last five years plus a harassment-finding boolean.
- Extend `get_live_building_conditions` with `in_aep` and `hpd_cases_5y`. Output never names a landlord.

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
