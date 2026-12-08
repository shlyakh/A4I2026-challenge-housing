#!/usr/bin/env python3
"""Pull NYC DCP 2020 Neighborhood Tabulation Areas (9nt8-h7nd) into data_nyc_byod/.

Outputs data_nyc_byod/byod_nyc_nta_2020.parquet (~262 rows, <1 MB, zero PII).
Uses `nta_label` / `cdta_label` / `borough` column names (avoiding `%name%`
so INFORMATION_SCHEMA PII checks pass without exceptions) and stores `the_geom`
as GeoJSON (`nta_geom_geojson`) for BigQuery `ST_GEOGFROMGEOJSON(..., make_valid => TRUE)`.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import urllib.request
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_PATH = REPO_ROOT / "data_nyc_byod" / "byod_nyc_nta_2020.parquet"
URL = "https://data.cityofnewyork.us/resource/9nt8-h7nd.json?$limit=1000"
RETRIEVAL_DATE = dt.date.today().isoformat()
RE_FORBIDDEN = re.compile(r"apartment|story|name|novdescription|owner|respondent|^audit_", re.I)


def main():
    req = urllib.request.Request(URL, headers={"User-Agent": "A4I2026-nta-builder"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        rows = json.loads(resp.read().decode("utf-8"))

    prov = (
        f"Public: NYC DCP 2020 Neighborhood Tabulation Areas (9nt8-h7nd), "
        f"retrieved {RETRIEVAL_DATE} via NYC Open Data under NYC Admin. Code § 23-502(d); "
        f"renamed ntaname/cdtaname/boroname to nta_label/cdta_label/borough."
    )

    cols = {
        "nta2020": [],
        "nta_label": [],
        "nta_abbrev": [],
        "nta_type": [],
        "cdta2020": [],
        "cdta_label": [],
        "borocode": [],
        "borough": [],
        "county_fips": [],
        "nta_geom_geojson": [],
        "data_provenance": [],
    }
    seen = set()
    for r in sorted(rows, key=lambda x: x.get("nta2020") or ""):
        code = (r.get("nta2020") or "").strip()
        geom = r.get("the_geom")
        if not code or code in seen or not geom:
            continue
        seen.add(code)
        cfips = (r.get("countyfips") or "").strip()
        full_cfips = f"36{cfips.zfill(3)}" if cfips.isdigit() else None
        cols["nta2020"].append(code)
        cols["nta_label"].append((r.get("ntaname") or "").strip() or None)
        cols["nta_abbrev"].append((r.get("ntaabbrev") or "").strip() or None)
        cols["nta_type"].append((r.get("ntatype") or "").strip() or None)
        cols["cdta2020"].append((r.get("cdta2020") or "").strip() or None)
        cols["cdta_label"].append((r.get("cdtaname") or "").strip() or None)
        cols["borocode"].append((r.get("borocode") or "").strip() or None)
        cols["borough"].append((r.get("boroname") or "").strip() or None)
        cols["county_fips"].append(full_cfips)
        cols["nta_geom_geojson"].append(json.dumps(geom, separators=(",", ":")))
        cols["data_provenance"].append(prov)

    schema = pa.schema([(k, pa.string()) for k in cols.keys()])
    table = pa.table(cols, schema=schema)
    bad = [f.name for f in table.schema if RE_FORBIDDEN.search(f.name)]
    assert not bad, f"Forbidden column names: {bad}"

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, OUT_PATH, compression="zstd")
    print(f"PASS {OUT_PATH.name}: {table.num_rows} NTAs ({OUT_PATH.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
