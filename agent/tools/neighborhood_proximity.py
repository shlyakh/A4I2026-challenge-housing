"""NYC Address -> 2020 NTA Neighborhood & Proximity Intelligence tools.

Supports two backends seamlessly:
  - local (default when data_nyc_byod/ exists and A4I_BACKEND != 'bigquery'):
      Reads directly from data_nyc/ and data_nyc_byod/ Parquet files using pyarrow
      so you can test locally before deploying to GCP.
  - bigquery (when A4I_BACKEND=bigquery):
      Queries <project>.a4i_housing BYOD & starter tables directly in BigQuery.

Ground rules enforced:
  - Zero PII: strips apartment/unit numbers and coarsens exact street numbers to 100-block.
  - Zero `audit_*` demographic fields in any query or returned dict.
  - Excludes DECOY-*, commercial, and closed cases from active habitability corroboration.
  - Always returns the mandatory `evidence_boundary` caveat.
"""

from __future__ import annotations

import json
import math
import os
import re
import urllib.parse
import urllib.request
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any

EVIDENCE_BOUNDARY = (
    "Building and block-level public record. It does not prove conditions inside "
    "this tenant's unit and is not the tenant's own open case."
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_NYC_DIR = REPO_ROOT / "data_nyc"
DATA_BYOD_DIR = REPO_ROOT / "data_nyc_byod"

RE_UNIT = re.compile(
    r"(?i)\b(?:apt\.?|apartment|unit|suite|ste\.?|rm\.?|room|fl\.?|floor)\s*[:#]?\s*[A-Za-z0-9\-]+"
    r"|\s*#[A-Za-z0-9\-]+"
)
RE_COORDS = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")
RE_QUEENS_HYPHEN = re.compile(r"^(\d+)-\d+\s+(.+)$")
RE_STREET_NUM = re.compile(r"^(\d+)\s+(.+)$")

STREET_EXPANSIONS = {
    r"\bST\b": "STREET",
    r"\bAVE\b": "AVENUE",
    r"\bAV\b": "AVENUE",
    r"\bPL\b": "PLACE",
    r"\bBLVD\b": "BOULEVARD",
    r"\bRD\b": "ROAD",
    r"\bDR\b": "DRIVE",
    r"\bPKWY\b": "PARKWAY",
    r"\bLN\b": "LANE",
    r"\bCT\b": "COURT",
    r"\bE\b": "EAST",
    r"\bW\b": "WEST",
    r"\bN\b": "NORTH",
    r"\bS\b": "SOUTH",
}

BOROUGH_ALIASES = {
    "manhattan": "Manhattan",
    "new york": "Manhattan",
    "ny": "Manhattan",
    "mn": "Manhattan",
    "bronx": "Bronx",
    "the bronx": "Bronx",
    "bx": "Bronx",
    "brooklyn": "Brooklyn",
    "kings": "Brooklyn",
    "bk": "Brooklyn",
    "queens": "Queens",
    "qn": "Queens",
    "staten island": "Staten Island",
    "richmond": "Staten Island",
    "si": "Staten Island",
}


def coarsen_user_address(raw_text: str) -> str:
    """Strip unit/apartment identifiers and floor exact street numbers to 100-block."""
    cleaned = RE_UNIT.sub("", raw_text or "").strip(" ,")
    # Split off trailing borough/city/state/zip after comma for block coarsening
    parts = [p.strip() for p in cleaned.split(",") if p.strip()]
    street_part = parts[0] if parts else cleaned
    rest = ", ".join(parts[1:])

    # Already formatted as "NNN block of ..." or "NNN Block ..."
    if re.search(r"(?i)\bblock\b", street_part):
        coarsened = street_part
    else:
        mq = RE_QUEENS_HYPHEN.match(street_part)
        if mq:
            coarsened = f"{mq.group(1)}-00 block of {mq.group(2).strip().upper()}"
        else:
            ms = RE_STREET_NUM.match(street_part)
            if ms:
                floored = (int(ms.group(1)) // 100) * 100
                coarsened = f"{floored} block of {ms.group(2).strip().upper()}"
            else:
                coarsened = street_part
    return f"{coarsened}, {rest}" if rest else coarsened


def _normalize_block_key(text: str) -> str:
    s = coarsen_user_address(text).split(",")[0].upper()
    s = re.sub(r"\bBLOCK OF\b", "BLOCK", s)
    for pat, repl in STREET_EXPANSIONS.items():
        s = re.sub(pat, repl, s)
    s = re.sub(r"[^A-Z0-9\-\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _pt_in_ring(x: float, y: float, ring: list[tuple[float, float]]) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-15) + xi):
            inside = not inside
        j = i
    return inside


def _use_bigquery() -> bool:
    backend = os.environ.get("A4I_BACKEND", "auto").strip().lower()
    if backend == "bigquery":
        return True
    if backend == "local":
        return False
    return not (DATA_BYOD_DIR / "byod_hpd_open_bldg.parquet").exists()


@lru_cache(maxsize=1)
def _load_local_index() -> dict[str, Any]:
    """Load local NYC Parquet datasets once into fast in-memory spatial indexes."""
    import pyarrow.parquet as pq

    nta_tbl = pq.read_table(DATA_BYOD_DIR / "byod_nyc_nta_2020.parquet")
    ntas = []
    nta_by_id = {}
    nta_grid: dict[tuple[int, int], list[int]] = defaultdict(list)

    for row in nta_tbl.to_pylist():
        geom = json.loads(row["nta_geom_geojson"])
        polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        rings = []
        min_x = min_y = 1e9
        max_x = max_y = -1e9
        for poly in polys:
            outer = [(float(p[0]), float(p[1])) for p in poly[0]]
            for x, y in outer:
                min_x = min(min_x, x)
                max_x = max(max_x, x)
                min_y = min(min_y, y)
                max_y = max(max_y, y)
            rings.append(outer)
        idx = len(ntas)
        rec = {
            "nta2020": row["nta2020"],
            "nta_label": row["nta_label"],
            "cdta2020": row["cdta2020"],
            "cdta_label": row["cdta_label"],
            "borough": row["borough"],
            "borocode": row["borocode"],
            "bbox": (min_x, min_y, max_x, max_y),
            "centroid": (round((min_y + max_y) / 2, 6), round((min_x + max_x) / 2, 6)),
            "rings": rings,
        }
        ntas.append(rec)
        nta_by_id[rec["nta2020"]] = rec
        for gx in range(int(math.floor(min_x / 0.02)), int(math.floor(max_x / 0.02)) + 1):
            for gy in range(int(math.floor(min_y / 0.02)), int(math.floor(max_y / 0.02)) + 1):
                nta_grid[(gx, gy)].append(idx)

    def find_nta(lat: float, lon: float) -> str | None:
        for idx in nta_grid.get((int(math.floor(lon / 0.02)), int(math.floor(lat / 0.02))), ()):
            x0, y0, x1, y1 = ntas[idx]["bbox"]
            if x0 <= lon <= x1 and y0 <= lat <= y1:
                for ring in ntas[idx]["rings"]:
                    if _pt_in_ring(lon, lat, ring):
                        return ntas[idx]["nta2020"]
        return None

    pluto_tbl = pq.read_table(
        DATA_BYOD_DIR / "byod_pluto_residential_lots.parquet",
        columns=["bbl", "unitsres", "yearbuilt", "bldgclass", "likely_rent_stabilized_era"],
    )
    pluto_map = {
        b: (u or 0, yb, bc, bool(s))
        for b, u, yb, bc, s in zip(
            pluto_tbl["bbl"].to_pylist(),
            pluto_tbl["unitsres"].to_pylist(),
            pluto_tbl["yearbuilt"].to_pylist(),
            pluto_tbl["bldgclass"].to_pylist(),
            pluto_tbl["likely_rent_stabilized_era"].to_pylist(),
        )
    }

    conh_tbl = pq.read_table(DATA_BYOD_DIR / "byod_hpd_conh.parquet")
    conh_map = {r["bbl"]: r for r in conh_tbl.to_pylist()}

    hpd_tbl = pq.read_table(DATA_BYOD_DIR / "byod_hpd_open_bldg.parquet")
    hpd_rows = []
    hpd_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    block_lookup: dict[str, tuple[float, float, str, str]] = {}

    nta_stats = {
        n["nta2020"]: {
            "hpd_buildings_with_open_viols": 0,
            "open_a_total": 0,
            "open_b_total": 0,
            "open_c_total": 0,
            "open_rent_impairing_total": 0,
            "open_rent_impairing_6m_plus_total": 0,
            "open_heat_hotwater_total": 0,
            "hpd_matched_pluto_units": 0,
            "likely_rent_stabilized_bldgs": 0,
            "conh_pilot_buildings": 0,
            "starter_tracts_in_nta": 0,
            "starter_renter_units": 0,
            "starter_severe_rb_hh": 0,
            "starter_annual_evictions": 0,
            "starter_open_311": 0,
        }
        for n in ntas
    }

    for r in hpd_tbl.to_pylist():
        lat, lon = float(r["latitude"]), float(r["longitude"])
        nta_id = find_nta(lat, lon)
        bbl = r["bbl"]
        units, yb, bc, stab = pluto_map.get(bbl, (None, None, None, False))
        in_conh = bbl in conh_map
        rec = {
            "bbl": bbl,
            "block_address": r["block_address"],
            "nta2020": nta_id,
            "lat": lat,
            "lon": lon,
            "open_a": int(r["open_a"] or 0),
            "open_b": int(r["open_b"] or 0),
            "open_c": int(r["open_c"] or 0),
            "open_rent_impairing": int(r["open_rent_impairing"] or 0),
            "open_rent_impairing_6m_plus": int(r["open_rent_impairing_6m_plus"] or 0),
            "open_heat_hotwater": int(r["open_heat_hotwater"] or 0),
            "open_past_correct_by": int(r["open_past_correct_by"] or 0),
            "latest_nov_date": str(r["latest_nov_date"]) if r["latest_nov_date"] else None,
            "unitsres": units,
            "likely_rent_stabilized_era": stab,
            "in_conh_pilot": in_conh,
        }
        idx = len(hpd_rows)
        hpd_rows.append(rec)
        hpd_grid[(int(math.floor(lon / 0.005)), int(math.floor(lat / 0.005)))].append(idx)

        if rec["block_address"]:
            bk = _normalize_block_key(rec["block_address"])
            if bk not in block_lookup:
                boro_lbl = nta_by_id[nta_id]["borough"] if nta_id else ""
                block_lookup[bk] = (lat, lon, rec["block_address"], boro_lbl)

        if nta_id:
            st = nta_stats[nta_id]
            st["hpd_buildings_with_open_viols"] += 1
            st["open_a_total"] += rec["open_a"]
            st["open_b_total"] += rec["open_b"]
            st["open_c_total"] += rec["open_c"]
            st["open_rent_impairing_total"] += rec["open_rent_impairing"]
            st["open_rent_impairing_6m_plus_total"] += rec["open_rent_impairing_6m_plus"]
            st["open_heat_hotwater_total"] += rec["open_heat_hotwater"]
            if units:
                st["hpd_matched_pluto_units"] += units
            if stab:
                st["likely_rent_stabilized_bldgs"] += 1
            if in_conh:
                st["conh_pilot_buildings"] += 1

    # Starter ACS + Evictions (pre-aggregated by tract!) + Active Residential 311 (no DECOY-*)
    ev_tbl = pq.read_table(
        DATA_NYC_DIR / "court_eviction_filings.parquet",
        columns=["census_tract_geoid", "nonpayment_filings_count", "holdover_or_no_fault_filings_count"],
    )
    ev_by_tract: dict[str, int] = defaultdict(int)
    for g, np_c, ho_c in zip(
        ev_tbl["census_tract_geoid"].to_pylist(),
        ev_tbl["nonpayment_filings_count"].to_pylist(),
        ev_tbl["holdover_or_no_fault_filings_count"].to_pylist(),
    ):
        ev_by_tract[g] += int(np_c or 0) + int(ho_c or 0)

    acs_tbl = pq.read_table(
        DATA_NYC_DIR / "acs_tract_housing_tenure.parquet",
        columns=["census_tract_geoid", "renter_occupied_units", "renter_hh_rent_50_pct_plus_count", "latitude", "longitude"],
    )
    for g, ru, srb, lat, lon in zip(
        acs_tbl["census_tract_geoid"].to_pylist(),
        acs_tbl["renter_occupied_units"].to_pylist(),
        acs_tbl["renter_hh_rent_50_pct_plus_count"].to_pylist(),
        acs_tbl["latitude"].to_pylist(),
        acs_tbl["longitude"].to_pylist(),
    ):
        nta_id = find_nta(float(lat), float(lon))
        if nta_id:
            st = nta_stats[nta_id]
            st["starter_tracts_in_nta"] += 1
            st["starter_renter_units"] += int(ru or 0)
            st["starter_severe_rb_hh"] += int(srb or 0)
            st["starter_annual_evictions"] += ev_by_tract[g]

    c311_tbl = pq.read_table(
        DATA_NYC_DIR / "municipal_311_housing_complaints.parquet",
        columns=[
            "request_id", "block_address", "census_tract_geoid", "property_type",
            "raw_complaint_type", "inspection_status", "created_date", "closed_date",
            "latitude", "longitude",
        ],
    )
    active_311 = []
    for r in c311_tbl.to_pylist():
        rid = str(r["request_id"] or "")
        if (
            rid.startswith("DECOY-")
            or r["property_type"] != "Residential"
            or r["closed_date"] is not None
            or not str(r["inspection_status"] or "").startswith("Open")
        ):
            continue
        lat, lon = float(r["latitude"]), float(r["longitude"])
        nta_id = find_nta(lat, lon)
        if nta_id:
            nta_stats[nta_id]["starter_open_311"] += 1
        active_311.append({
            "request_id": rid,
            "block_address": r["block_address"],
            "census_tract_geoid": r["census_tract_geoid"],
            "raw_complaint_type": r["raw_complaint_type"],
            "inspection_status": r["inspection_status"],
            "created_date": str(r["created_date"]) if r["created_date"] else None,
            "lat": lat,
            "lon": lon,
        })

    return {
        "ntas": ntas,
        "nta_by_id": nta_by_id,
        "find_nta": find_nta,
        "hpd_rows": hpd_rows,
        "hpd_grid": hpd_grid,
        "block_lookup": block_lookup,
        "nta_stats": nta_stats,
        "active_311": active_311,
    }


def _geosearch_nyc(query: str) -> dict[str, Any] | None:
    """Resolve a NYC street address using NYC DCP's free public GeoSearch API."""
    if os.environ.get("A4I_ALLOW_GEOSEARCH", "1") == "0":
        return None
    url = "https://geosearch.planninglabs.nyc/v2/search?" + urllib.parse.urlencode({"text": query, "size": 1})
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "A4I2026-housing-navigator"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        feats = payload.get("features") or []
        if not feats:
            return None
        feat = feats[0]
        lon, lat = feat["geometry"]["coordinates"]
        props = feat.get("properties") or {}
        return {
            "lat": round(float(lat), 6),
            "lon": round(float(lon), 6),
            "borough": props.get("borough") or "",
            "coarsened_block": coarsen_user_address(props.get("label") or query),
            "resolution_method": "nyc_planning_geosearch",
        }
    except Exception:
        return None


def _resolve_address_bigquery(raw: str, boro_norm: str, coarsened_input: str) -> dict[str, Any]:
    """Resolve address, NTA name/code, or coordinates directly against BigQuery (Cloud Run mode)."""
    from google.cloud import bigquery

    project = os.environ.get("GOOGLE_CLOUD_PROJECT") or bigquery.Client().project
    dataset = os.environ.get("A4I_DATASET", "a4i_housing")
    client = bigquery.Client(project=project, location="US")

    mc = RE_COORDS.match(raw)
    if mc:
        lat, lon = float(mc.group(1)), float(mc.group(2))
        sql = f"""
            SELECT nta2020, nta_label, borough
            FROM `{project}.{dataset}.byod_nyc_nta_2020`
            WHERE ST_CONTAINS(nta_geom, ST_GEOGPOINT(@lon, @lat))
            LIMIT 1
        """
        cfg = bigquery.QueryJobConfig(query_parameters=[
            bigquery.ScalarQueryParameter("lat", "FLOAT64", lat),
            bigquery.ScalarQueryParameter("lon", "FLOAT64", lon),
        ])
        rows = list(client.query(sql, job_config=cfg).result())
        row = dict(rows[0].items()) if rows else {}
        return {
            "status": "resolved",
            "coarsened_query": f"{lat:.4f}, {lon:.4f}",
            "latitude": lat,
            "longitude": lon,
            "nta2020": row.get("nta2020"),
            "nta_label": row.get("nta_label"),
            "borough": row.get("borough") or boro_norm,
            "resolution_method": "coordinates",
        }

    # Try NTA code or neighborhood name match first when input has no street digits
    if not re.search(r"\d", raw):
        sql = f"""
            SELECT
              nta2020, nta_label, borough,
              ST_Y(ST_CENTROID(nta_geom)) AS lat,
              ST_X(ST_CENTROID(nta_geom)) AS lon
            FROM `{project}.{dataset}.byod_nyc_nta_2020`
            WHERE (LOWER(nta2020) = LOWER(@q) OR LOWER(nta_label) LIKE CONCAT('%', LOWER(@q), '%'))
              AND (@boro = '' OR LOWER(borough) = LOWER(@boro))
            ORDER BY (LOWER(nta_label) = LOWER(@q)) DESC, LENGTH(nta_label) ASC
            LIMIT 1
        """
        cfg = bigquery.QueryJobConfig(query_parameters=[
            bigquery.ScalarQueryParameter("q", "STRING", raw),
            bigquery.ScalarQueryParameter("boro", "STRING", boro_norm),
        ])
        rows = list(client.query(sql, job_config=cfg).result())
        if rows:
            r = dict(rows[0].items())
            return {
                "status": "resolved",
                "coarsened_query": r["nta_label"],
                "latitude": round(float(r["lat"]), 6),
                "longitude": round(float(r["lon"]), 6),
                "nta2020": r["nta2020"],
                "nta_label": r["nta_label"],
                "borough": r["borough"],
                "resolution_method": "bigquery_nta_match",
            }

    # Try NYC Planning GeoSearch -> map point to BigQuery NTA
    geo_query = f"{coarsened_input}, {boro_norm}, NY" if boro_norm else f"{coarsened_input}, New York, NY"
    geo = _geosearch_nyc(geo_query)
    if geo:
        sql = f"""
            SELECT nta2020, nta_label, borough
            FROM `{project}.{dataset}.byod_nyc_nta_2020`
            WHERE ST_CONTAINS(nta_geom, ST_GEOGPOINT(@lon, @lat))
            LIMIT 1
        """
        cfg = bigquery.QueryJobConfig(query_parameters=[
            bigquery.ScalarQueryParameter("lat", "FLOAT64", geo["lat"]),
            bigquery.ScalarQueryParameter("lon", "FLOAT64", geo["lon"]),
        ])
        rows = list(client.query(sql, job_config=cfg).result())
        row = dict(rows[0].items()) if rows else {}
        return {
            "status": "resolved",
            "coarsened_query": geo["coarsened_block"],
            "latitude": geo["lat"],
            "longitude": geo["lon"],
            "nta2020": row.get("nta2020"),
            "nta_label": row.get("nta_label"),
            "borough": row.get("borough") or geo["borough"],
            "resolution_method": geo["resolution_method"],
        }

    return {
        "status": "not_found",
        "coarsened_query": coarsened_input,
        "message": "Could not resolve address/neighborhood via BigQuery NTA table or NYC GeoSearch.",
    }


def resolve_nyc_address(address_or_neighborhood: str, borough: str = "") -> dict[str, Any]:
    """Resolve a NYC street address, 100-block, neighborhood name, or lat/lon to coordinates and 2020 NTA.

    Strips apartment/unit numbers and coarsens exact street addresses to the 100-block
    before returning. Never stores or echoes unit numbers.
    """
    raw = (address_or_neighborhood or "").strip()
    if not raw:
        return {"status": "need_more_info", "message": "Provide a NYC street address, 100-block, neighborhood name, or lat,lon."}

    boro_norm = BOROUGH_ALIASES.get(borough.strip().lower(), borough.strip())
    coarsened_input = coarsen_user_address(raw)
    if _use_bigquery():
        return _resolve_address_bigquery(raw, boro_norm, coarsened_input)
    idx = _load_local_index()

    # 1. Direct coordinates "lat, lon"
    mc = RE_COORDS.match(raw)
    if mc:
        lat, lon = float(mc.group(1)), float(mc.group(2))
        nta_id = idx["find_nta"](lat, lon)
        nta = idx["nta_by_id"].get(nta_id) if nta_id else None
        return {
            "status": "resolved",
            "coarsened_query": f"{lat:.4f}, {lon:.4f}",
            "latitude": lat,
            "longitude": lon,
            "nta2020": nta["nta2020"] if nta else None,
            "nta_label": nta["nta_label"] if nta else None,
            "borough": nta["borough"] if nta else boro_norm,
            "resolution_method": "coordinates",
        }

    # 2. Neighborhood (NTA code or name) match
    q_low = raw.lower()
    for n in idx["ntas"]:
        if boro_norm and n["borough"].lower() != boro_norm.lower():
            continue
        if q_low == n["nta2020"].lower() or q_low == n["nta_label"].lower():
            lat, lon = n["centroid"]
            return {
                "status": "resolved",
                "coarsened_query": n["nta_label"],
                "latitude": lat,
                "longitude": lon,
                "nta2020": n["nta2020"],
                "nta_label": n["nta_label"],
                "borough": n["borough"],
                "resolution_method": "nta_exact_match",
            }
    partial_ntas = [
        n for n in idx["ntas"]
        if (not boro_norm or n["borough"].lower() == boro_norm.lower())
        and (q_low in n["nta_label"].lower() or q_low in (n["cdta_label"] or "").lower())
    ]
    if partial_ntas and not re.search(r"\d", raw):
        n = partial_ntas[0]
        lat, lon = n["centroid"]
        return {
            "status": "resolved",
            "coarsened_query": n["nta_label"],
            "latitude": lat,
            "longitude": lon,
            "nta2020": n["nta2020"],
            "nta_label": n["nta_label"],
            "borough": n["borough"],
            "other_matching_ntas": [x["nta_label"] for x in partial_ntas[1:5]],
            "resolution_method": "nta_partial_match",
        }

    # 3. Local 100-block index match (works 100% offline!)
    bk = _normalize_block_key(raw)
    if bk in idx["block_lookup"]:
        lat, lon, baddr, boro_lbl = idx["block_lookup"][bk]
        nta_id = idx["find_nta"](lat, lon)
        nta = idx["nta_by_id"].get(nta_id) if nta_id else None
        return {
            "status": "resolved",
            "coarsened_query": baddr,
            "latitude": lat,
            "longitude": lon,
            "nta2020": nta["nta2020"] if nta else None,
            "nta_label": nta["nta_label"] if nta else None,
            "borough": nta["borough"] if nta else boro_lbl,
            "resolution_method": "local_hpd_block_match",
        }

    # 4. Live NYC Planning GeoSearch fallback (keyless official NYC DCP geocoder)
    geo_query = f"{coarsened_input}, {boro_norm}, NY" if boro_norm else f"{coarsened_input}, New York, NY"
    geo = _geosearch_nyc(geo_query)
    if geo:
        nta_id = idx["find_nta"](geo["lat"], geo["lon"])
        nta = idx["nta_by_id"].get(nta_id) if nta_id else None
        return {
            "status": "resolved",
            "coarsened_query": geo["coarsened_block"],
            "latitude": geo["lat"],
            "longitude": geo["lon"],
            "nta2020": nta["nta2020"] if nta else None,
            "nta_label": nta["nta_label"] if nta else None,
            "borough": nta["borough"] if nta else geo["borough"],
            "resolution_method": geo["resolution_method"],
        }

    return {
        "status": "not_found",
        "coarsened_query": coarsened_input,
        "message": "Could not resolve address/neighborhood locally or via NYC GeoSearch. Try adding the borough or a nearby NYC neighborhood name (e.g., Flatbush, Harlem, Mott Haven).",
    }


def build_map_url(
    lat: float,
    lon: float,
    coarsened_label: str = "",
    nta2020: str | None = None,
    radius_m: int = 120,
    wider_radius_m: int = 400,
    metric: str = "open_c",
    show_311_pins: bool = True,
    focus_mode: str = "address",
    top_nearby: list[dict[str, Any]] | None = None,
) -> str:
    """Build a PII-safe deep-link URL to the NYC neighborhood map focused on a chat address."""
    base = os.environ.get("A4I_MAP_BASE_URL", "http://localhost:8080").rstrip("/")
    safe_label = coarsen_user_address(coarsened_label) if coarsened_label else "Chat Location"
    params = {
        "lat": f"{float(lat):.6f}",
        "lon": f"{float(lon):.6f}",
        "label": safe_label,
        "r1": str(int(radius_m)),
        "r2": str(int(wider_radius_m)),
        "metric": metric,
        "pins": "1" if show_311_pins else "0",
        "mode": focus_mode,
    }
    if nta2020:
        params["nta"] = nta2020
    if top_nearby:
        compact = [
            {
                "a": r.get("block_address") or "Nearby block",
                "d": r.get("distance_m"),
                "c": r.get("open_c", 0),
                "b": r.get("open_b", 0),
                "h": r.get("open_heat_hotwater", 0),
                "ri": r.get("open_rent_impairing_6m_plus", 0),
                "la": round(float(r["latitude"]), 5) if r.get("latitude") is not None else None,
                "lo": round(float(r["longitude"]), 5) if r.get("longitude") is not None else None,
            }
            for r in top_nearby[:8]
        ]
        params["nearby"] = json.dumps(compact, separators=(",", ":"))
    return f"{base}/?{urllib.parse.urlencode(params)}"


def _report_from_bigquery(
    lat: float,
    lon: float,
    radius_m: int,
    wider_radius_m: int,
    focus_mode: str = "address",
) -> dict[str, Any]:
    from google.cloud import bigquery

    project = os.environ.get("GOOGLE_CLOUD_PROJECT") or bigquery.Client().project
    dataset = os.environ.get("A4I_DATASET", "a4i_housing")
    client = bigquery.Client(project=project, location="US")
    params = [
        bigquery.ScalarQueryParameter("lat", "FLOAT64", float(lat)),
        bigquery.ScalarQueryParameter("lon", "FLOAT64", float(lon)),
        bigquery.ScalarQueryParameter("r1", "INT64", int(radius_m)),
        bigquery.ScalarQueryParameter("r2", "INT64", int(wider_radius_m)),
    ]

    nta_sql = f"""
        SELECT s.*
        FROM `{project}.{dataset}.byod_nyc_nta_2020` n
        JOIN `{project}.{dataset}.byod_neighborhood_summary` s USING (nta2020)
        WHERE ST_CONTAINS(n.nta_geom, ST_GEOGPOINT(@lon, @lat))
        LIMIT 1
    """
    nta_rows = list(client.query(nta_sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result())
    nta_full = dict(nta_rows[0].items()) if nta_rows else None
    nta_out = (
        {"nta2020": nta_full.get("nta2020"), "nta_label": nta_full.get("nta_label"), "borough": nta_full.get("borough")}
        if (nta_full and focus_mode == "address")
        else nta_full
    )

    prox_sql = f"""
        SELECT
          COUNTIF(ST_DWITHIN(bldg_geom, ST_GEOGPOINT(@lon, @lat), @r1)) AS bldgs_r1,
          IFNULL(SUM(IF(ST_DWITHIN(bldg_geom, ST_GEOGPOINT(@lon, @lat), @r1), open_b, 0)), 0) AS open_b_r1,
          IFNULL(SUM(IF(ST_DWITHIN(bldg_geom, ST_GEOGPOINT(@lon, @lat), @r1), open_c, 0)), 0) AS open_c_r1,
          IFNULL(SUM(IF(ST_DWITHIN(bldg_geom, ST_GEOGPOINT(@lon, @lat), @r1), open_rent_impairing_6m_plus, 0)), 0) AS open_ri_6m_r1,
          IFNULL(SUM(IF(ST_DWITHIN(bldg_geom, ST_GEOGPOINT(@lon, @lat), @r1), open_heat_hotwater, 0)), 0) AS open_heat_r1,
          COUNT(*) AS bldgs_r2,
          IFNULL(SUM(open_b), 0) AS open_b_r2,
          IFNULL(SUM(open_c), 0) AS open_c_r2,
          IFNULL(SUM(open_rent_impairing_6m_plus), 0) AS open_ri_6m_r2,
          IFNULL(SUM(open_heat_hotwater), 0) AS open_heat_r2,
          MAX(latest_nov_date) AS latest_nov_date
        FROM `{project}.{dataset}.byod_hpd_open_bldg`
        WHERE ST_DWITHIN(bldg_geom, ST_GEOGPOINT(@lon, @lat), @r2)
    """
    prox_row = dict(list(client.query(prox_sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result())[0].items())
    if prox_row.get("latest_nov_date"):
        prox_row["latest_nov_date"] = str(prox_row["latest_nov_date"])

    top_sql = f"""
        SELECT
          ROUND(ST_DISTANCE(b.bldg_geom, ST_GEOGPOINT(@lon, @lat)), 1) AS distance_m,
          b.block_address,
          b.open_c,
          b.open_b,
          b.open_rent_impairing_6m_plus,
          b.open_heat_hotwater,
          b.unitsres,
          b.open_bc_per_unit,
          (c.bbl IS NOT NULL) AS in_conh_pilot,
          CAST(b.latest_nov_date AS STRING) AS latest_nov_date,
          b.latitude,
          b.longitude
        FROM `{project}.{dataset}.byod_hpd_open_bldg` b
        LEFT JOIN `{project}.{dataset}.byod_hpd_conh` c USING (bbl)
        WHERE ST_DWITHIN(b.bldg_geom, ST_GEOGPOINT(@lon, @lat), @r2)
        ORDER BY b.open_c DESC, b.open_b DESC, distance_m ASC
        LIMIT 8
    """
    top_nearby = [
        dict(r.items())
        for r in client.query(top_sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result()
    ]

    return {
        "backend": "bigquery",
        "focus_mode": focus_mode,
        "query_point": {"latitude": lat, "longitude": lon, "radius_m": radius_m, "wider_radius_m": wider_radius_m},
        "neighborhood": nta_out,
        "proximity": prox_row,
        "top_nearby_violations": top_nearby,
        "evidence_boundary": EVIDENCE_BOUNDARY,
    }


def get_neighborhood_and_proximity_report(
    lat: float,
    lon: float,
    radius_m: int = 120,
    wider_radius_m: int = 400,
    coarsened_label: str = "",
    focus_mode: str = "address",
) -> dict[str, Any]:
    """Return proximity stats + top nearby violations with distances, plus a zoomed-in map_url.

    When focus_mode='address' (default for a specific street address/block), omits general
    NTA-wide totals and focuses on the queried building's 120m/400m proximity and top nearby
    open violations with distances. Use focus_mode='neighborhood' for general NTA overviews.
    """
    if _use_bigquery():
        report = _report_from_bigquery(lat, lon, radius_m, wider_radius_m, focus_mode=focus_mode)
        nta_code = (report.get("neighborhood") or {}).get("nta2020")
        report["map_url"] = build_map_url(
            lat, lon, coarsened_label, nta_code, radius_m, wider_radius_m,
            focus_mode=focus_mode, top_nearby=report.get("top_nearby_violations"),
        )
        return report

    idx = _load_local_index()
    nta_id = idx["find_nta"](float(lat), float(lon))
    nta_meta = idx["nta_by_id"].get(nta_id) if nta_id else None

    neighborhood = None
    if nta_meta:
        if focus_mode == "address":
            neighborhood = {
                "nta2020": nta_meta["nta2020"],
                "nta_label": nta_meta["nta_label"],
                "borough": nta_meta["borough"],
            }
        else:
            st = idx["nta_stats"][nta_id]
            bc_total = st["open_b_total"] + st["open_c_total"]
            bc_per_100 = round(100.0 * bc_total / st["hpd_matched_pluto_units"], 2) if st["hpd_matched_pluto_units"] else None
            srb_pct = round(100.0 * st["starter_severe_rb_hh"] / st["starter_renter_units"], 1) if st["starter_renter_units"] else None
            ev_1k = round(1000.0 * st["starter_annual_evictions"] / st["starter_renter_units"], 1) if st["starter_renter_units"] else None
            neighborhood = {
                "nta2020": nta_meta["nta2020"],
                "nta_label": nta_meta["nta_label"],
                "cdta2020": nta_meta["cdta2020"],
                "cdta_label": nta_meta["cdta_label"],
                "borough": nta_meta["borough"],
                "hpd_buildings_with_open_viols": st["hpd_buildings_with_open_viols"],
                "open_b_total": st["open_b_total"],
                "open_c_total": st["open_c_total"],
                "open_bc_per_100_units": bc_per_100,
                "open_rent_impairing_6m_plus_total": st["open_rent_impairing_6m_plus_total"],
                "open_heat_hotwater_total": st["open_heat_hotwater_total"],
                "conh_pilot_buildings": st["conh_pilot_buildings"],
                "likely_rent_stabilized_bldgs": st["likely_rent_stabilized_bldgs"],
                "starter_tracts_in_nta": st["starter_tracts_in_nta"],
                "starter_severe_rent_burden_pct": srb_pct,
                "starter_evictions_per_1k_renters": ev_1k,
                "starter_open_311": st["starter_open_311"],
            }

    # Spatial proximity scan on 0.005° grid (~400-550m cells)
    max_r = max(radius_m, wider_radius_m)
    cell_span = max(1, int(math.ceil((max_r / 111000.0) / 0.005)) + 1)
    gx0, gy0 = int(math.floor(lon / 0.005)), int(math.floor(lat / 0.005))

    def init_bucket():
        return {
            "hpd_buildings": 0,
            "open_b": 0,
            "open_c": 0,
            "open_rent_impairing_6m_plus": 0,
            "open_heat_hotwater": 0,
            "conh_pilot_buildings": 0,
            "likely_rent_stabilized_bldgs": 0,
            "latest_nov_date": None,
        }

    b_r1, b_r2 = init_bucket(), init_bucket()
    top_nearby = []

    for dx in range(-cell_span, cell_span + 1):
        for dy in range(-cell_span, cell_span + 1):
            for ridx in idx["hpd_grid"].get((gx0 + dx, gy0 + dy), ()):
                row = idx["hpd_rows"][ridx]
                d_m = _haversine_m(lat, lon, row["lat"], row["lon"])
                if d_m > max_r:
                    continue
                for limit_m, bucket in ((radius_m, b_r1), (wider_radius_m, b_r2)):
                    if d_m <= limit_m:
                        bucket["hpd_buildings"] += 1
                        bucket["open_b"] += row["open_b"]
                        bucket["open_c"] += row["open_c"]
                        bucket["open_rent_impairing_6m_plus"] += row["open_rent_impairing_6m_plus"]
                        bucket["open_heat_hotwater"] += row["open_heat_hotwater"]
                        if row["in_conh_pilot"]:
                            bucket["conh_pilot_buildings"] += 1
                        if row["likely_rent_stabilized_era"]:
                            bucket["likely_rent_stabilized_bldgs"] += 1
                        if row["latest_nov_date"] and (
                            bucket["latest_nov_date"] is None or row["latest_nov_date"] > bucket["latest_nov_date"]
                        ):
                            bucket["latest_nov_date"] = row["latest_nov_date"]
                if d_m <= wider_radius_m:
                    bc_per_u = round((row["open_b"] + row["open_c"]) / row["unitsres"], 3) if row["unitsres"] else None
                    top_nearby.append({
                        "distance_m": round(d_m, 1),
                        "block_address": row["block_address"],
                        "open_c": row["open_c"],
                        "open_b": row["open_b"],
                        "open_rent_impairing_6m_plus": row["open_rent_impairing_6m_plus"],
                        "open_heat_hotwater": row["open_heat_hotwater"],
                        "unitsres": row["unitsres"],
                        "open_bc_per_unit": bc_per_u,
                        "in_conh_pilot": row["in_conh_pilot"],
                        "latest_nov_date": row["latest_nov_date"],
                        "latitude": row["lat"],
                        "longitude": row["lon"],
                    })

    top_nearby.sort(key=lambda x: (-x["open_c"], -x["open_b"], x["distance_m"]))
    top_nearby_out = top_nearby[:8]

    nearby_311 = []
    for c in idx["active_311"]:
        d_m = _haversine_m(lat, lon, c["lat"], c["lon"])
        if d_m <= wider_radius_m:
            nearby_311.append({
                "distance_m": round(d_m, 1),
                "request_id": c["request_id"],
                "block_address": c["block_address"],
                "raw_complaint_type": c["raw_complaint_type"],
                "created_date": c["created_date"],
            })
    nearby_311.sort(key=lambda x: x["distance_m"])

    return {
        "backend": "local_parquet",
        "focus_mode": focus_mode,
        "query_point": {"latitude": lat, "longitude": lon, "radius_m": radius_m, "wider_radius_m": wider_radius_m},
        "map_url": build_map_url(
            lat, lon, coarsened_label, nta_id, radius_m, wider_radius_m,
            focus_mode=focus_mode, top_nearby=top_nearby_out,
        ),
        "neighborhood": neighborhood,
        "same_block_proximity": b_r1,
        "wider_area_proximity": b_r2,
        "top_nearby_violations": top_nearby_out,
        "nearby_active_residential_311": nearby_311[:5],
        "evidence_boundary": EVIDENCE_BOUNDARY,
        "data_provenance": (
            "NYC Open Data HPD Violations (wvxf-dwi5), PLUTO (64uk-42ks), CONH Pilot (bzxi-2tsw), "
            "2020 NTAs (9nt8-h7nd), plus starter ACS 5-Year & modeled quarterly eviction baselines."
        ),
    }
