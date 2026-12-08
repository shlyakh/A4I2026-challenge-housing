# Added data sources: licence and privacy review (NYC)

Agents for Impact 2026, housing challenge. Reviewed 8 December 2026.

This document records which outside data sources we added to the five starter tables, why each one clears the organisers' bring-your-own-data rules, and which relevant sources we looked at and left out.

## The five rules

From the challenge README ("Augment, do not replace"). A source must clear all five. Sources that are public domain, CC0, or US Government / municipal open-data works are the ones the organisers call safe.

| # | Rule | Why the organisers set it |
|---|---|---|
| 1 | No NonCommercial licence (CC BY-NC) | Winning projects are promoted publicly |
| 2 | No NoDerivatives licence (CC BY-ND) | Building derived outputs is the task |
| 3 | No Share-Alike licence (ODbL, CC BY-SA) | It would encumber the repository |
| 4 | No individual-level personal data | No tenant names, unit numbers or individual eviction defendants |
| 5 | No unstated licence | Unlicensed material grants no reuse rights |

## Sources that pass

| Source | What we use it for | 1 NC | 2 ND | 3 SA | 4 Personal data | 5 Licence stated |
|---|---|---|---|---|---|---|
| **NYC HPD Housing Maintenance Code Violations** (NYC Open Data `wvxf-dwi5`) | Live open violations on the tenant's block by class, hazard type and correct-by date (`inspectiondate >= 2026-09-01` + supplemental `rentimpairing = 'Y'` since `2024-01-01`; all 5 boroughs, 80,063 buildings) | Pass | Pass | Pass | Pass, with handling (below) | Pass, on the Open Data Law (below) |
| **NYC DCP PLUTO** (NYC Open Data `64uk-42ks`) | Multifamily residential unit counts (`unitsres >= 3`, all 5 boroughs, 171,814 lots) to normalise violations per unit and flag pre-1974 6+-unit era buildings | Pass | Pass | Pass | Pass (`ownername` and `address` excluded at pull time) | Pass, on the Open Data Law (below) |
| **NYC HPD CONH Pilot Building List** (NYC Open Data `bzxi-2tsw`) | Building-level distress flags (`bqi`, AEP, 7A, HPD/DOB vacate, harassment finding; 1,576 buildings) | Pass | Pass | Pass | Pass (building-level flags only; no names or addresses) | Pass, on the Open Data Law (below) |
| **NYC DCP 2020 Neighborhood Tabulation Areas (NTAs)** (NYC Open Data `9nt8-h7nd`) | Official 262 NYC neighborhood & Community District boundaries for neighborhood rollups and spatial clustering | Pass | Pass | Pass | Pass (geographic polygons only) | Pass, on the Open Data Law (below) |
| **NOAA GHCN-Daily, Central Park station** (`bigquery-public-data.ghcn_d`) | Daily overnight low (`TMIN`) and daytime high (`TMAX`) temperatures for the heat-rule check | Pass | Pass | Pass | Pass (weather only) | Pass (US Government work) |
| **US Census TIGER/Line NY Tracts** (`bigquery-public-data.geo_census_tracts.census_tracts_new_york`) | Fallback spatial tract assignment for NYC buildings outside the 168 sampled starter polygons | Pass | Pass | Pass | Pass (geographic polygons only) | Pass (US Government work) |
| **Housing rules as statute text** (heat season thresholds, Right to Counsel age rule, rent-impairing note) | Deterministic rule checks (`byod_rules`, `verified_by_human = FALSE`) | Pass | Pass | Pass | Pass (no data about people) | Pass (law, not a dataset) |

Reviewed and cleared on the same basis as the HPD violations data, for use if time allows:

| Source | What it would add | Handling needed |
|---|---|---|
| HPD Buildings Selected for the Alternative Enforcement Program (`hcir-3275`) | Flag that a building is under enhanced city enforcement | None beyond counts |
| HPD Housing Litigations (`59kj-x8nc`) | Count of city housing cases against a building, harassment finding | Drop the `respondent` column and any name field at download |
| NYC 311 Service Requests, heat and hot water (`erm2-nwe9`) | Heat complaints per tract this season; under-reporting comparison | No free-text columns; aggregate to tract |
| US Census Bureau ACS / TIGER (already in the starter data) | Further tract measures | Acknowledge the Census Bureau as source |

### Why NYC Open Data passes rule 5

The portal page for the HPD dataset shows the licence as "unspecified", which on its face looks like a rule 5 failure. We rely on the city's Open Data Law instead:

- **NYC Administrative Code § 23-502(d)** (Local Law 11 of 2012) requires that public data sets be "made available without any registration requirement, license requirement or restrictions on their use". The city may ask that reusers identify the source and version and describe any modifications.
- **NYC Open Data Technical Standards Manual**: on publication, datasets "become a public resource available to anyone, without restriction or licensing requirements."

This makes the data a municipal open-data work, which is the category the organisers list as safe. **This reading has not been confirmed by the organisers. Ask a coach before the deck is final.** One point against it: NYC.gov's general website terms reserve rights in site materials; our reading is that those terms cover the website and the statute covers the datasets.

Sources:
- Local Law 11 of 2012 text: https://cityofnewyork.github.io/opendatatsm/LocalLaw11of2012.html
- Technical Standards Manual: https://opendata.cityofnewyork.us/wp-content/uploads/NYC_OpenData_TechnicalStandardsManual.pdf
- Dataset pages:
  - HPD Violations (`wvxf-dwi5`): https://data.cityofnewyork.us/Housing-Development/Housing-Maintenance-Code-Violations/wvxf-dwi5
  - DCP PLUTO (`64uk-42ks`): https://data.cityofnewyork.us/City-Government/Primary-Land-Use-Tax-Lot-Output-PLUTO-/64uk-42ks
  - HPD CONH Pilot (`bzxi-2tsw`): https://data.cityofnewyork.us/Housing-Development/Certification-of-No-Harassment-CONH-Pilot-Building/bzxi-2tsw
  - DCP 2020 NTAs (`9nt8-h7nd`): https://data.cityofnewyork.us/City-Government/2020-Neighborhood-Tabulation-Areas-NTAs-/9nt8-h7nd
- NYC.gov terms: https://www.nyc.gov/html/data/terms.html

### How the HPD data passes rule 4

The raw dataset is building-level but carries unit detail. It passes only because of what we do to it:

- `apartment` and `story` are never downloaded.
- The free-text violation description, which can contain unit references, is used only to derive hazard flags during loading and is then dropped along with the raw table.
- Only counts per building and 100-block are kept. No owner, agent or tenant names are in the data we pull.
- The agent reports counts and dates, with the statement that block-level records do not prove conditions in one apartment.

### Why NOAA passes

Works of the US Government are in the public domain under 17 U.S.C. § 105. Google's public-dataset listing passes the source's terms through unchanged. We read it in place in BigQuery; nothing is downloaded or redistributed.

### Attribution line for the deck

> Building-condition & lot data: NYC HPD Housing Maintenance Code Violations (`wvxf-dwi5`, open violations since 2026-09-01 plus open rent-impairing violations since 2024-01-01), NYC DCP PLUTO (`64uk-42ks`, multifamily lots `unitsres >= 3`), NYC HPD CONH Pilot Building List (`bzxi-2tsw`), and NYC DCP 2020 NTAs (`9nt8-h7nd`), retrieved 8 December 2026 via NYC Open Data under NYC Admin. Code § 23-502(d). Modifications: all 5 NYC boroughs; unit identifiers, owner names, street addresses and free-text descriptions removed; aggregated to 10-character BBL, 100-block, and 2020 NTA. Temperature & tract boundaries: NOAA GHCN-Daily (Central Park `USW00094728`) and US Census TIGER/Line NY Tracts via BigQuery public datasets (US Government works, 17 U.S.C. § 105).

## Relevant sources that did not pass

Each of these holds information that would help a tenant's case. None is in the build.

| Source | Relevant information it holds | Rule failed | Detail |
|---|---|---|---|
| **NY housing court filings via the Housing Data Coalition** (`housing-data-coalition/oca`) | Real eviction filings by address and landlord; would replace the modeled filings table | 1 and 3 | Licensed CC BY-NC-SA 4.0 |
| **nycdb database dumps** | Pre-joined NYC housing tables (violations, registrations, rent stabilisation) | 1 and 3 | Dumps are CC BY-NC-SA 4.0; code is AGPL-3.0. Use the raw city datasets instead |
| **OpenStreetMap and anything derived from it** | Walking and transit routes to court or clinic | 3 | ODbL share-alike; named by the organisers as the most likely trap |
| **MTA transit feeds (GTFS)** | Whether the tenant can reach court by 9am | 2, in effect | Free to use, but the terms say users "will not modify or delete any of the data". Filtering it into BigQuery is arguably a modification |
| **HPD Registration Contacts** (`feu5-w2e2`) | Who owns and manages the building | 4 | Personal names of owners and agents |
| **NYC Marshal Evictions** (`6z8x-wfk4`) | Executed evictions by address | 4 | Apartment numbers and court index numbers link to individual households. Tract-level counts only would be arguable; we did not pursue it |
| **Eviction Lab (Princeton) data** | Eviction filing trends and baselines | Not cleared | ODC-BY 1.0 is an attribution licence, so it does not break rules 1 to 3, but it is not public domain, CC0 or a government work. Left out because it is outside the organisers' safe list, not because of a named ban |
| **JustFix "Who Owns What"** | Landlord portfolio: other buildings with the same owner | 3 and 4 | Code is GPL-3.0; it is built on HPD registration contacts (names) |
| **NY State Unified Court System, direct** | Court calendars and case status | 5 | No open-data release of filings; researchers get extracts through the coalition above |
| **NY State open data (data.ny.gov)** | State housing and benefits datasets | Borderline on 5 | Stated terms exist but grant a "non-exclusive, revocable license", not public-domain status. Not needed today, so not used |

Sources for the licence findings:
- Housing Data Coalition OCA: https://github.com/housing-data-coalition/oca
- nycdb: https://github.com/nycdb/nycdb
- MTA developer terms: https://www.mta.info/developers/terms-and-conditions
- Eviction Lab downloads: https://data-downloads.evictionlab.org/
- JustFix: https://github.com/JustFixNYC
- NY State open data terms: https://data.ny.gov/download/77gx-ii52/application/pdf

## Not reviewed

Possibly relevant, but we did not clear their licences today and they are not in the build: HPD Complaints and Problems (`ygpa-z7cr`, about 16 million rows), HPD vacate orders (`tb8q-a3ar`), Department of Finance tax lien sale lists (`9rz4-mjek`), Department of Buildings violations, Health Department datasets, the city's Displacement Risk Index, HUD datasets, NYCHA developments. The NYC Open Data items would rest on the same Open Data Law argument as above.

## What still needs a human check

- The organisers' ruling on the Open Data Law argument for rule 5.
- The live wording of the NYC Open Data FAQ, which we read through a mirror.
- That the loaded tables contain no `apartment`, `story`, name or description columns (run the schema check in `tests/test_byod_hpd.py`).
