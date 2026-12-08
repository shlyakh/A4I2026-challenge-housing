#!/usr/bin/env python3
"""Pull, sanitize, aggregate, and save NYC BYOD GeoParquet files into data_nyc_byod/.

Sources (all approved per ANTIGRAVITY_BYOD_NYC.md Ground Rule 6):
  1. NYC Open Data HPD Housing Maintenance Code Violations (wvxf-dwi5)
     -> aggregated strictly to 1 row / 10-char BBL in byod_hpd_open_bldg.parquet
        (GeoParquet v1.0.0 WKB bldg_geom, 100-block coarsened block_address,
         zero apartment/story/name/novdescription fields).
  2. NYC DCP PLUTO Residential Lots (64uk-42ks)
     -> unitsres > 0, borocode IN (1..4) in NYC bbox, ownername & address excluded
        -> byod_pluto_residential_lots.parquet.
  3. NYC HPD CONH Pilot Building List (bzxi-2tsw)
     -> ~1.2k distressed buildings keyed by 10-char BBL, zero names/addresses
        -> byod_hpd_conh.parquet.
  4. Curated NYC statutory operational rules (draft, verified_by_human=False)
     -> byod_rules.parquet.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import struct
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_NYC_DIR = REPO_ROOT / "data_nyc"
OUT_DIR = REPO_ROOT / "data_nyc_byod"

SODA_TOKEN = os.environ.get("SODA_TOKEN", "").strip()
USER_AGENT = "A4I2026-challenge-housing-byod-builder"
MAX_HPD_ROWS = 300_000
PAGE_LIMIT = 50_000

RETRIEVAL_DATE = dt.date.today().isoformat()
TODAY = dt.date.today()
SIX_MONTHS_AGO = TODAY - dt.timedelta(days=183)

RE_10_DIGITS = re.compile(r"^(\d{10})")
RE_QUEENS_HYPHEN = re.compile(r"^(\d+)-\d+")
RE_LEADING_DIGITS = re.compile(r"^(\d+)")
RE_HEAT = re.compile(r"HEAT|HOT WATER", re.I)
RE_MOLD_LEAK = re.compile(r"MOLD|MOULD|LEAK|WATER DAMAGE|SEEPAGE|DAMP", re.I)
RE_PESTS = re.compile(r"ROACH|MICE|MOUSE|RAT|RODENT|VERMIN|PEST|BEDBUG", re.I)
RE_LEAD = re.compile(r"LEAD|PEELING PAINT", re.I)
RE_ELEC_GAS = re.compile(r"ELECTR|WIRING|OUTLET|BREAKER|GAS\b|STOVE", re.I)
RE_FORBIDDEN_COL = re.compile(
    r"apartment|story|name|novdescription|owner|respondent|^audit_", re.I
)


def soda_get(dataset_id: str, params: dict, tries: int = 5, timeout: int = 90):
    url = f"https://data.cityofnewyork.us/resource/{dataset_id}.json?" + urllib.parse.urlencode(params)
    headers = {"User-Agent": USER_AGENT}
    if SODA_TOKEN:
        headers["X-App-Token"] = SODA_TOKEN
    delay = 2.0
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            if attempt == tries - 1:
                raise RuntimeError(f"Failed Socrata GET {dataset_id}: {exc}") from exc
            time.sleep(delay)
            delay *= 2
    raise RuntimeError(f"Exhausted retries for {dataset_id}")


def soda_csv_header(dataset_id: str, tries: int = 5) -> list[str]:
    url = f"https://data.cityofnewyork.us/resource/{dataset_id}.csv?$limit=1"
    headers = {"User-Agent": USER_AGENT}
    if SODA_TOKEN:
        headers["X-App-Token"] = SODA_TOKEN
    delay = 2.0
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=45) as resp:
                first_line = resp.readline().decode("utf-8").strip()
            return [c.strip().strip('"') for c in first_line.split(",")]
        except Exception as exc:
            if attempt == tries - 1:
                raise RuntimeError(f"Failed CSV header {dataset_id}: {exc}") from exc
            time.sleep(delay)
            delay *= 2
    raise RuntimeError(f"Exhausted retries for CSV header {dataset_id}")


def soda_count(dataset_id: str, where_clause: str) -> int:
    rows = soda_get(dataset_id, {"$select": "count(*) AS n", "$where": where_clause})
    return int(rows[0]["n"]) if rows else 0


def soda_pull_paged(dataset_id: str, select_cols: list[str], where_clause: str, order_col: str):
    all_rows = []
    offset = 0
    while True:
        batch = soda_get(
            dataset_id,
            {
                "$select": ",".join(select_cols),
                "$where": where_clause,
                "$order": order_col,
                "$limit": PAGE_LIMIT,
                "$offset": offset,
            },
        )
        all_rows.extend(batch)
        print(f"  [{dataset_id}] offset={offset:,} -> {len(batch):,} rows (total={len(all_rows):,})", flush=True)
        if len(batch) < PAGE_LIMIT:
            break
        offset += PAGE_LIMIT
    return all_rows


def compute_nyc_bbox() -> dict[str, float]:
    lats, lons = [], []
    for fn in ("acs_tract_housing_tenure.parquet", "municipal_311_housing_complaints.parquet"):
        tbl = pq.read_table(DATA_NYC_DIR / fn, columns=["latitude", "longitude"])
        for lat, lon in zip(tbl["latitude"].to_pylist(), tbl["longitude"].to_pylist()):
            if lat is not None and lon is not None:
                lats.append(float(lat))
                lons.append(float(lon))
    return {
        "min_lat": round(min(lats) - 0.01, 6),
        "max_lat": round(max(lats) + 0.01, 6),
        "min_lon": round(min(lons) - 0.01, 6),
        "max_lon": round(max(lons) + 0.01, 6),
    }


def clean_bbl(bbl_raw, boro_raw, block_raw, lot_raw) -> str | None:
    if bbl_raw:
        m = RE_10_DIGITS.match(str(bbl_raw).strip())
        if m:
            return m.group(1)
    if boro_raw and block_raw and lot_raw:
        b = str(boro_raw).strip()
        bl = str(block_raw).strip()
        lt = str(lot_raw).strip()
        if b in ("1", "2", "3", "4", "5") and bl.isdigit() and lt.isdigit():
            return f"{b}{bl.zfill(5)}{lt.zfill(4)}"
    return None


def coarsen_block_address(housenumber: str | None, streetname: str | None) -> str | None:
    st = (streetname or "").strip().upper()
    hn = (housenumber or "").strip()
    if not st or not hn:
        return None
    mq = RE_QUEENS_HYPHEN.match(hn)
    if mq:
        return f"{mq.group(1)}-00 block of {st}"
    md = RE_LEADING_DIGITS.match(hn)
    if md:
        floored = (int(md.group(1)) // 100) * 100
        return f"{floored} block of {st}"
    return None


def parse_iso_date(val: str | None) -> dt.date | None:
    if not val or len(val) < 10:
        return None
    try:
        return dt.date.fromisoformat(val[:10])
    except ValueError:
        return None


def wkb_point(lon: float, lat: float) -> bytes:
    # Little-endian WKB Point (type=1)
    return struct.pack("<BIdd", 1, 1, lon, lat)


def make_geoparquet_meta(geom_col: str) -> dict[bytes, bytes]:
    geo = {
        "version": "1.0.0",
        "primary_column": geom_col,
        "columns": {
            geom_col: {
                "encoding": "WKB",
                "geometry_types": ["Point"],
                "edges": "spherical",
            }
        },
    }
    return {b"geo": json.dumps(geo).encode("utf-8")}


def build_hpd_open_bldg(bbox: dict[str, float]) -> dict:
    ds_id = "wvxf-dwi5"
    print("\n=== 1. HPD Open Violations (wvxf-dwi5) ===", flush=True)
    header = set(soda_csv_header(ds_id))
    select_cols = [
        "violationid", "buildingid", "boroid", "block", "lot", "bbl", "bin",
        "housenumber", "streetname", "zip", "class", "inspectiondate",
        "novissueddate", "originalcorrectbydate", "newcorrectbydate",
        "currentstatus", "violationstatus", "rentimpairing", "novdescription",
        "latitude", "longitude",
    ]
    missing = [c for c in select_cols if c not in header]
    if missing:
        raise RuntimeError(f"HPD CSV header missing expected columns: {missing}")
    print(f"  CSV header verified: all {len(select_cols)} columns present.", flush=True)

    bbox_where = (
        "violationstatus = 'Open' "
        "AND boroid IN ('1','2','3','4','5') "
        "AND latitude IS NOT NULL AND longitude IS NOT NULL"
    )

    # Single GROUP BY query to size all months at once (instead of 20 sequential counts)
    monthly = soda_get(
        ds_id,
        {
            "$select": "date_trunc_ym(inspectiondate) AS ym, count(*) AS n",
            "$where": f"{bbox_where} AND inspectiondate >= '2025-01-01T00:00:00'",
            "$group": "date_trunc_ym(inspectiondate)",
            "$order": "ym DESC",
            "$limit": 100,
        },
        timeout=120,
    )
    cum = 0
    cutoff = dt.date(2025, 1, 1)
    selected_cnt = 0
    for m in monthly:
        ym_str = (m.get("ym") or "")[:10]
        n = int(m.get("n") or 0)
        if not ym_str:
            continue
        if cum + n <= MAX_HPD_ROWS or cum == 0:
            cum += n
            cutoff = dt.date.fromisoformat(ym_str)
            selected_cnt = cum
        else:
            break
    where_main = f"{bbox_where} AND inspectiondate >= '{cutoff.isoformat()}T00:00:00'"
    print(f"  monthly sizing chose inspectiondate >= {cutoff.isoformat()} -> {selected_cnt:,} rows", flush=True)

    need_ri_supp = cutoff > SIX_MONTHS_AGO
    where_ri = (
        f"{bbox_where} AND rentimpairing = 'Y' "
        f"AND inspectiondate >= '2024-01-01T00:00:00' "
        f"AND inspectiondate < '{cutoff.isoformat()}T00:00:00'"
    )
    ri_cnt = soda_count(ds_id, where_ri) if need_ri_supp else 0
    if need_ri_supp:
        print(f"  supplemental rentimpairing='Y' (2024-01-01..{cutoff.isoformat()}) -> {ri_cnt:,} rows", flush=True)

    raw_rows = soda_pull_paged(ds_id, select_cols, where_main, "violationid")
    if need_ri_supp and ri_cnt > 0:
        raw_rows.extend(soda_pull_paged(ds_id, select_cols, where_ri, "violationid"))

    # Deduplicate on violationid
    seen_vid = set()
    dropped_coords = 0
    dropped_bbl = 0
    bldgs = {}

    for r in raw_rows:
        vid = r.get("violationid")
        if not vid or vid in seen_vid:
            continue
        seen_vid.add(vid)

        try:
            lat = float(r["latitude"])
            lon = float(r["longitude"])
        except (KeyError, TypeError, ValueError):
            dropped_coords += 1
            continue
        if not (bbox["min_lat"] <= lat <= bbox["max_lat"] and bbox["min_lon"] <= lon <= bbox["max_lon"]):
            dropped_coords += 1
            continue

        bbl = clean_bbl(r.get("bbl"), r.get("boroid"), r.get("block"), r.get("lot"))
        if not bbl:
            dropped_bbl += 1
            continue

        entry = bldgs.get(bbl)
        if entry is None:
            entry = {
                "bbl": bbl,
                "hpd_building_id": None,
                "block_addr_latest": (dt.date(1900, 1, 1), None),
                "open_a": 0,
                "open_b": 0,
                "open_c": 0,
                "open_rent_impairing": 0,
                "open_rent_impairing_6m_plus": 0,
                "open_heat_hotwater": 0,
                "open_mold_leak": 0,
                "open_pests": 0,
                "open_lead": 0,
                "open_electrical_gas": 0,
                "open_past_correct_by": 0,
                "latest_nov_date": None,
                "lat_sum": 0.0,
                "lon_sum": 0.0,
                "pt_cnt": 0,
            }
            bldgs[bbl] = entry

        if not entry["hpd_building_id"] and r.get("buildingid"):
            entry["hpd_building_id"] = str(r["buildingid"]).strip()

        insp_d = parse_iso_date(r.get("inspectiondate")) or dt.date(1900, 1, 1)
        ba = coarsen_block_address(r.get("housenumber"), r.get("streetname"))
        if ba and insp_d >= entry["block_addr_latest"][0]:
            entry["block_addr_latest"] = (insp_d, ba)

        vclass = (r.get("class") or "").strip().upper()
        if vclass == "A":
            entry["open_a"] += 1
        elif vclass == "B":
            entry["open_b"] += 1
        elif vclass == "C":
            entry["open_c"] += 1

        nov_d = parse_iso_date(r.get("novissueddate"))
        if nov_d and (entry["latest_nov_date"] is None or nov_d > entry["latest_nov_date"]):
            entry["latest_nov_date"] = nov_d

        is_ri = (r.get("rentimpairing") or "").strip().upper() == "Y"
        if is_ri:
            entry["open_rent_impairing"] += 1
            if nov_d and nov_d <= SIX_MONTHS_AGO:
                entry["open_rent_impairing_6m_plus"] += 1

        desc = r.get("novdescription") or ""
        if RE_HEAT.search(desc):
            entry["open_heat_hotwater"] += 1
        if RE_MOLD_LEAK.search(desc):
            entry["open_mold_leak"] += 1
        if RE_PESTS.search(desc):
            entry["open_pests"] += 1
        if RE_LEAD.search(desc):
            entry["open_lead"] += 1
        if RE_ELEC_GAS.search(desc):
            entry["open_electrical_gas"] += 1

        corr_d = parse_iso_date(r.get("newcorrectbydate")) or parse_iso_date(r.get("originalcorrectbydate"))
        if corr_d and corr_d < TODAY:
            entry["open_past_correct_by"] += 1

        entry["lat_sum"] += lat
        entry["lon_sum"] += lon
        entry["pt_cnt"] += 1

    prov = (
        f"Public: NYC Open Data HPD Housing Maintenance Code Violations (wvxf-dwi5), "
        f"retrieved {RETRIEVAL_DATE}, violationstatus='Open', boroid IN (1..4), "
        f"inspectiondate>={cutoff.isoformat()}"
        + (" + rentimpairing='Y' since 2024-01-01" if need_ri_supp else "")
        + "; aggregated to 10-char BBL (no unit numbers, names, or raw narratives)."
    )

    sorted_bbls = sorted(bldgs.keys())
    cols = defaultdict(list)
    for bbl in sorted_bbls:
        e = bldgs[bbl]
        lat_c = round(e["lat_sum"] / e["pt_cnt"], 6)
        lon_c = round(e["lon_sum"] / e["pt_cnt"], 6)
        cols["bbl"].append(e["bbl"])
        cols["hpd_building_id"].append(e["hpd_building_id"])
        cols["block_address"].append(e["block_addr_latest"][1])
        cols["open_a"].append(e["open_a"])
        cols["open_b"].append(e["open_b"])
        cols["open_c"].append(e["open_c"])
        cols["open_rent_impairing"].append(e["open_rent_impairing"])
        cols["open_rent_impairing_6m_plus"].append(e["open_rent_impairing_6m_plus"])
        cols["open_heat_hotwater"].append(e["open_heat_hotwater"])
        cols["open_mold_leak"].append(e["open_mold_leak"])
        cols["open_pests"].append(e["open_pests"])
        cols["open_lead"].append(e["open_lead"])
        cols["open_electrical_gas"].append(e["open_electrical_gas"])
        cols["open_past_correct_by"].append(e["open_past_correct_by"])
        cols["latest_nov_date"].append(e["latest_nov_date"])
        cols["latitude"].append(lat_c)
        cols["longitude"].append(lon_c)
        cols["bldg_geom"].append(wkb_point(lon_c, lat_c))
        cols["data_provenance"].append(prov)

    schema = pa.schema(
        [
            ("bbl", pa.string()),
            ("hpd_building_id", pa.string()),
            ("block_address", pa.string()),
            ("open_a", pa.int64()),
            ("open_b", pa.int64()),
            ("open_c", pa.int64()),
            ("open_rent_impairing", pa.int64()),
            ("open_rent_impairing_6m_plus", pa.int64()),
            ("open_heat_hotwater", pa.int64()),
            ("open_mold_leak", pa.int64()),
            ("open_pests", pa.int64()),
            ("open_lead", pa.int64()),
            ("open_electrical_gas", pa.int64()),
            ("open_past_correct_by", pa.int64()),
            ("latest_nov_date", pa.date32()),
            ("latitude", pa.float64()),
            ("longitude", pa.float64()),
            ("bldg_geom", pa.binary()),
            ("data_provenance", pa.string()),
        ],
        metadata=make_geoparquet_meta("bldg_geom"),
    )
    table = pa.table(cols, schema=schema)
    out_path = OUT_DIR / "byod_hpd_open_bldg.parquet"
    pq.write_table(table, out_path, compression="zstd")
    print(
        f"  Wrote {out_path.name}: {table.num_rows:,} buildings ({out_path.stat().st_size:,} bytes) "
        f"[dedup_raw={len(seen_vid):,}, dropped_coords={dropped_coords:,}, dropped_bbl={dropped_bbl:,}]",
        flush=True,
    )
    return {
        "rows": table.num_rows,
        "bytes": out_path.stat().st_size,
        "cutoff": cutoff.isoformat(),
        "need_ri_supp": need_ri_supp,
        "raw_dedup": len(seen_vid),
        "dropped_coords": dropped_coords,
        "dropped_bbl": dropped_bbl,
    }


def build_pluto_residential(bbox: dict[str, float]) -> dict:
    ds_id = "64uk-42ks"
    print("\n=== 2. NYC PLUTO Residential Lots (64uk-42ks) ===", flush=True)
    select_cols = [
        "borocode", "block", "lot", "bbl",
        "unitsres", "unitstotal", "yearbuilt", "bldgclass", "numfloors",
        "latitude", "longitude",
    ]
    where_clause = (
        "unitsres >= 3 AND borocode IN ('1','2','3','4','5') "
        "AND latitude IS NOT NULL AND longitude IS NOT NULL"
    )
    cnt = soda_count(ds_id, where_clause)
    print(f"  sizing PLUTO residential lots in bbox -> {cnt:,} rows", flush=True)
    raw_rows = soda_pull_paged(ds_id, select_cols, where_clause, "bbl")

    lots = {}
    for r in raw_rows:
        try:
            lat = float(r["latitude"])
            lon = float(r["longitude"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (bbox["min_lat"] <= lat <= bbox["max_lat"] and bbox["min_lon"] <= lon <= bbox["max_lon"]):
            continue
        bbl = clean_bbl(r.get("bbl"), r.get("borocode"), r.get("block"), r.get("lot"))
        if not bbl:
            continue
        try:
            unitsres = int(float(r["unitsres"]))
        except (KeyError, TypeError, ValueError):
            continue
        prev = lots.get(bbl)
        if prev is not None and prev["unitsres"] >= unitsres:
            continue
        try:
            unitstotal = int(float(r["unitstotal"])) if r.get("unitstotal") is not None else None
        except ValueError:
            unitstotal = None
        try:
            yearbuilt = int(float(r["yearbuilt"])) if r.get("yearbuilt") is not None else None
        except ValueError:
            yearbuilt = None
        try:
            numfloors = float(r["numfloors"]) if r.get("numfloors") is not None else None
        except ValueError:
            numfloors = None
        bldgclass = (r.get("bldgclass") or "").strip().upper() or None
        stab = bool(
            unitsres >= 6
            and yearbuilt is not None
            and 1 <= yearbuilt <= 1973
            and not (bldgclass or "").startswith("R")
        )
        lots[bbl] = {
            "bbl": bbl,
            "unitsres": unitsres,
            "unitstotal": unitstotal,
            "yearbuilt": yearbuilt,
            "bldgclass": bldgclass,
            "numfloors": numfloors,
            "likely_rent_stabilized_era": stab,
        }

    prov = (
        f"Public: NYC DCP Primary Land Use Tax Lot Output (PLUTO, 64uk-42ks), "
        f"retrieved {RETRIEVAL_DATE}, unitsres >= 3 (NYC Multiple Dwelling Law multifamily), borocode IN (1..4); "
        f"ownername and address excluded at pull time."
    )
    cols = defaultdict(list)
    for bbl in sorted(lots.keys()):
        e = lots[bbl]
        for k, v in e.items():
            cols[k].append(v)
        cols["data_provenance"].append(prov)

    schema = pa.schema([
        ("bbl", pa.string()),
        ("unitsres", pa.int64()),
        ("unitstotal", pa.int64()),
        ("yearbuilt", pa.int64()),
        ("bldgclass", pa.string()),
        ("numfloors", pa.float64()),
        ("likely_rent_stabilized_era", pa.bool_()),
        ("data_provenance", pa.string()),
    ])
    table = pa.table(cols, schema=schema)
    out_path = OUT_DIR / "byod_pluto_residential_lots.parquet"
    pq.write_table(table, out_path, compression="zstd")
    print(f"  Wrote {out_path.name}: {table.num_rows:,} lots ({out_path.stat().st_size:,} bytes)", flush=True)
    return {"rows": table.num_rows, "bytes": out_path.stat().st_size}


def build_conh() -> dict:
    ds_id = "bzxi-2tsw"
    print("\n=== 3. HPD CONH Pilot Building List (bzxi-2tsw) ===", flush=True)
    select_cols = [
        "building_id", "borocode", "block", "lot", "bqi",
        "aep_order", "discharged_7a", "hpd_vacate_order",
        "dob_vacate_order", "harassment_finding",
    ]
    raw_rows = soda_pull_paged(ds_id, select_cols, "building_id IS NOT NULL", "building_id")

    def as_bool(val) -> bool:
        return str(val or "").strip().upper() in ("Y", "YES", "TRUE", "1")

    bldgs = {}
    for r in raw_rows:
        bbl = clean_bbl(None, r.get("borocode"), r.get("block"), r.get("lot"))
        if not bbl or bbl in bldgs:
            continue
        bldgs[bbl] = {
            "bbl": bbl,
            "hpd_building_id": str(r.get("building_id") or "").strip() or None,
            "bqi_flag": as_bool(r.get("bqi")),
            "aep_order_flag": as_bool(r.get("aep_order")),
            "discharged_7a_flag": as_bool(r.get("discharged_7a")),
            "hpd_vacate_flag": as_bool(r.get("hpd_vacate_order")),
            "dob_vacate_flag": as_bool(r.get("dob_vacate_order")),
            "harassment_finding_flag": as_bool(r.get("harassment_finding")),
        }

    prov = (
        f"Public: NYC HPD CONH Pilot Building List (bzxi-2tsw), "
        f"retrieved {RETRIEVAL_DATE}; keyed by 10-char BBL, zero names/addresses."
    )
    cols = defaultdict(list)
    for bbl in sorted(bldgs.keys()):
        for k, v in bldgs[bbl].items():
            cols[k].append(v)
        cols["data_provenance"].append(prov)

    schema = pa.schema([
        ("bbl", pa.string()),
        ("hpd_building_id", pa.string()),
        ("bqi_flag", pa.bool_()),
        ("aep_order_flag", pa.bool_()),
        ("discharged_7a_flag", pa.bool_()),
        ("hpd_vacate_flag", pa.bool_()),
        ("dob_vacate_flag", pa.bool_()),
        ("harassment_finding_flag", pa.bool_()),
        ("data_provenance", pa.string()),
    ])
    table = pa.table(cols, schema=schema)
    out_path = OUT_DIR / "byod_hpd_conh.parquet"
    pq.write_table(table, out_path, compression="zstd")
    print(f"  Wrote {out_path.name}: {table.num_rows:,} buildings ({out_path.stat().st_size:,} bytes)", flush=True)
    return {"rows": table.num_rows, "bytes": out_path.stat().st_size}


def build_rules() -> dict:
    print("\n=== 4. NYC Statutory Operational Rules (byod_rules) ===", flush=True)
    prov = f"Curated NYC statutory operational rule (draft; awaiting human verification), built {RETRIEVAL_DATE}"
    rows = [
        (
            "RULE-NY-HEAT",
            "NYC Heat Season Minimum Indoor Temperatures",
            "NYC Admin. Code § 27-2029(a) (HPD heat and hot water rules)",
            "Heat season is October 1 to May 31. From 6am to 10pm, if it is below 55°F outside, inside must be at least 68°F. From 10pm to 6am, inside must be at least 62°F regardless of outside temperature.",
            "Residential NYC tenancy during Oct 1 - May 31 heat season",
            "",
            False,
            prov,
        ),
        (
            "RULE-NY-RTC-60",
            "NYC Right to Counsel Older Adult & Citywide Coverage",
            "NYC Local Law 20 of 2023 & Local Law 54 of 2021 (NYC Admin. Code §§ 26-1301, 26-1302)",
            "Right to Counsel also covers tenants aged 60 or older regardless of income; the programme operates in every ZIP code.",
            "NYC Housing Court eviction proceeding; tenant aged 60+ or household <= 200% FPL",
            "",
            False,
            prov,
        ),
        (
            "RULE-NY-RENT-IMPAIRING",
            "Rent-Impairing Violation Six-Month Rent Bar (Raise With Attorney)",
            "NY Multiple Dwelling Law § 302-a (court rent deposit under § 302-a(3)(c))",
            'A rent-impairing violation left uncorrected for six months after notice can bar recovery of rent (requires depositing disputed rent into court under MDL § 302-a(3)(c)); treat as "raise with the attorney", never as a conclusion.',
            "Open HPD rent-impairing violation uncorrected >= 6 months after NOV issued date",
            "",
            False,
            prov,
        ),
    ]
    names = [
        "rule_id", "rule_title", "citation", "rule_text",
        "applies_when", "source_url", "verified_by_human", "data_provenance",
    ]
    cols = {n: [r[i] for r in rows] for i, n in enumerate(names)}
    schema = pa.schema([
        ("rule_id", pa.string()),
        ("rule_title", pa.string()),
        ("citation", pa.string()),
        ("rule_text", pa.string()),
        ("applies_when", pa.string()),
        ("source_url", pa.string()),
        ("verified_by_human", pa.bool_()),
        ("data_provenance", pa.string()),
    ])
    table = pa.table(cols, schema=schema)
    out_path = OUT_DIR / "byod_rules.parquet"
    pq.write_table(table, out_path, compression="zstd")
    print(f"  Wrote {out_path.name}: {table.num_rows} rules ({out_path.stat().st_size:,} bytes)", flush=True)
    return {"rows": table.num_rows, "bytes": out_path.stat().st_size}


def verify_all_outputs():
    print("\n=== 5. Ground-Rule & Schema Verification ===", flush=True)
    for p in sorted(OUT_DIR.glob("*.parquet")):
        tbl = pq.read_table(p)
        bad_cols = [f.name for f in tbl.schema if RE_FORBIDDEN_COL.search(f.name)]
        assert not bad_cols, f"Forbidden column(s) in {p.name}: {bad_cols}"
        assert "data_provenance" in tbl.column_names, f"Missing data_provenance in {p.name}"
        if "bbl" in tbl.column_names:
            assert pa.types.is_string(tbl.schema.field("bbl").type), f"bbl not STRING in {p.name}"
            bbls = tbl["bbl"].to_pylist()
            assert len(bbls) == len(set(bbls)), f"Duplicate bbl in {p.name}"
            assert all(b and len(b) == 10 and b.isdigit() for b in bbls), f"Invalid bbl format in {p.name}"
        print(f"  PASS  {p.name:<38} {tbl.num_rows:>8,} rows  {p.stat().st_size:>10,} bytes", flush=True)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    bbox = compute_nyc_bbox()
    print(f"NYC padded bbox (±0.01°): {bbox}", flush=True)
    stats = {
        "bbox": bbox,
        "retrieval_date": RETRIEVAL_DATE,
        "hpd": build_hpd_open_bldg(bbox),
        "pluto": build_pluto_residential(bbox),
        "conh": build_conh(),
        "rules": build_rules(),
    }
    verify_all_outputs()
    print("\nSUMMARY JSON:", json.dumps(stats, indent=2), flush=True)


if __name__ == "__main__":
    main()
