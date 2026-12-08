#!/usr/bin/env python3
"""Slice A4I 2026 starter GeoParquet tables to New York City (metro_area == 'New York').

Reads the five 6-metro starter Parquet files in ``data/`` and writes a smaller,
schema-identical NYC-only slice into ``data_nyc/``, preserving exact Arrow/Parquet
column types, compression codecs, and GeoParquet v1.0.0 ``geo`` schema metadata.

Usage:
    python scripts/slice_data_nyc.py
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import struct

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SRC_DIR = REPO_ROOT / "data"
DEFAULT_OUT_DIR = REPO_ROOT / "data_nyc"
TARGET_METRO = "New York"
TARGET_STATE_CODE = "NY"
TARGET_STATE_FIPS = "36"

TABLES: list[tuple[str, str]] = [
    ("acs_tract_housing_tenure.parquet", "census_tract_geoid"),
    ("court_eviction_filings.parquet", "filing_record_id"),
    ("municipal_311_housing_complaints.parquet", "request_id"),
    ("rental_relief_program_bulletins.parquet", "bulletin_id"),
    ("municipal_housing_ordinance_statutes.parquet", "statute_section_id"),
]


def compute_wkb_bbox(wkb_values: list[bytes | None]) -> list[float]:
    """Compute [min_lon, min_lat, max_lon, max_lat] across 2D WKB geometries."""
    min_x, min_y = float("inf"), float("inf")
    max_x, max_y = float("-inf"), float("-inf")

    def _parse(buf: bytes, offset: int = 0) -> int:
        nonlocal min_x, min_y, max_x, max_y
        endian = "<" if buf[offset] == 1 else ">"
        offset += 1
        (gtype,) = struct.unpack_from(f"{endian}I", buf, offset)
        offset += 4
        if gtype == 1:  # Point
            x, y = struct.unpack_from(f"{endian}2d", buf, offset)
            offset += 16
            min_x, max_x = min(min_x, x), max(max_x, x)
            min_y, max_y = min(min_y, y), max(max_y, y)
        elif gtype == 2:  # LineString
            (npts,) = struct.unpack_from(f"{endian}I", buf, offset)
            offset += 4
            if npts > 0:
                coords = struct.unpack_from(f"{endian}{2 * npts}d", buf, offset)
                offset += 16 * npts
                xs, ys = coords[0::2], coords[1::2]
                min_x, max_x = min(min_x, min(xs)), max(max_x, max(xs))
                min_y, max_y = min(min_y, min(ys)), max(max_y, max(ys))
        elif gtype == 3:  # Polygon
            (nrings,) = struct.unpack_from(f"{endian}I", buf, offset)
            offset += 4
            for _ in range(nrings):
                (npts,) = struct.unpack_from(f"{endian}I", buf, offset)
                offset += 4
                if npts > 0:
                    coords = struct.unpack_from(f"{endian}{2 * npts}d", buf, offset)
                    offset += 16 * npts
                    xs, ys = coords[0::2], coords[1::2]
                    min_x, max_x = min(min_x, min(xs)), max(max_x, max(xs))
                    min_y, max_y = min(min_y, min(ys)), max(max_y, max(ys))
        elif gtype in (4, 5, 6, 7):  # Multi* / GeometryCollection
            (ngeoms,) = struct.unpack_from(f"{endian}I", buf, offset)
            offset += 4
            for _ in range(ngeoms):
                offset = _parse(buf, offset)
        else:
            raise ValueError(f"Unsupported 2D WKB geometry type: {gtype}")
        return offset

    for val in wkb_values:
        if val is not None:
            _parse(val, 0)
    return [min_x, min_y, max_x, max_y]


def update_geo_metadata_if_needed(table: pa.Table) -> pa.Table:
    """Preserve GeoParquet v1.0.0 metadata intact; update per-column bbox if present."""
    raw_meta = table.schema.metadata
    if not raw_meta or b"geo" not in raw_meta:
        return table

    geo_obj = json.loads(raw_meta[b"geo"].decode("utf-8"))
    changed = False
    for col_name, col_meta in geo_obj.get("columns", {}).items():
        if isinstance(col_meta, dict) and "bbox" in col_meta and col_name in table.column_names:
            col_meta["bbox"] = compute_wkb_bbox(table[col_name].to_pylist())
            changed = True

    if not changed:
        return table

    new_meta = dict(raw_meta)
    new_meta[b"geo"] = json.dumps(geo_obj).encode("utf-8")
    return table.replace_schema_metadata(new_meta)


def slice_tables(src_dir: Path, out_dir: Path, metro: str = TARGET_METRO) -> list[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    summary: list[dict] = []

    for filename, pk_col in TABLES:
        src_path = src_dir / filename
        if not src_path.is_file():
            raise FileNotFoundError(f"Missing source Parquet file: {src_path}")

        pf = pq.ParquetFile(src_path)
        compression = (
            pf.metadata.row_group(0).column(0).compression
            if pf.num_row_groups > 0
            else "ZSTD"
        )
        src_table = pq.read_table(src_path)
        sliced = src_table.filter(pc.equal(src_table["metro_area"], metro))
        sliced = update_geo_metadata_if_needed(sliced)

        out_path = out_dir / filename
        pq.write_table(sliced, out_path, compression=compression)

        summary.append(
            {
                "filename": filename,
                "pk_col": pk_col,
                "compression": compression,
                "cols": sliced.num_columns,
                "src_rows": src_table.num_rows,
                "out_rows": sliced.num_rows,
                "src_bytes": src_path.stat().st_size,
                "out_bytes": out_path.stat().st_size,
            }
        )

    return summary


def verify_nyc_slice(src_dir: Path, out_dir: Path) -> None:
    loaded: dict[str, pa.Table] = {}

    for filename, pk_col in TABLES:
        src_table = pq.read_table(src_dir / filename)
        out_table = pq.read_table(out_dir / filename)
        loaded[filename] = out_table

        # 1. Exact Arrow schema & field types
        if not out_table.schema.equals(src_table.schema, check_metadata=False):
            raise AssertionError(f"{filename}: Arrow schema mismatch against source")

        # 2. Metadata & GeoParquet v1.0.0 validation
        src_meta = src_table.schema.metadata or {}
        out_meta = out_table.schema.metadata or {}
        if set(src_meta.keys()) != set(out_meta.keys()):
            raise AssertionError(f"{filename}: schema metadata keys changed")
        if b"geo" in src_meta:
            geo_json = json.loads(out_meta[b"geo"].decode("utf-8"))
            if geo_json.get("version") != "1.0.0":
                raise AssertionError(f"{filename}: GeoParquet version != 1.0.0")
            primary_col = geo_json.get("primary_column")
            if primary_col not in out_table.column_names:
                raise AssertionError(f"{filename}: missing GeoParquet primary_column {primary_col!r}")
            col_spec = geo_json["columns"][primary_col]
            if col_spec.get("encoding") != "WKB" or col_spec.get("edges") != "spherical":
                raise AssertionError(f"{filename}: unexpected GeoParquet column spec {col_spec}")

        # 3. Metro & state_code checks
        metros = set(out_table["metro_area"].to_pylist())
        states = set(out_table["state_code"].to_pylist())
        if metros != {TARGET_METRO}:
            raise AssertionError(f"{filename}: unexpected metro_area values {metros}")
        if states != {TARGET_STATE_CODE}:
            raise AssertionError(f"{filename}: unexpected state_code values {states}")

        # 4. Primary key non-null and unique
        pk_vals = out_table[pk_col].to_pylist()
        if any(v is None for v in pk_vals):
            raise AssertionError(f"{filename}: null values found in primary key {pk_col}")
        if len(set(pk_vals)) != len(pk_vals):
            raise AssertionError(f"{filename}: duplicate values found in primary key {pk_col}")

        # 5. Tract GEOID & county FIPS format checks
        if "census_tract_geoid" in out_table.column_names:
            geoids = out_table["census_tract_geoid"].to_pylist()
            bad_geoids = [
                g for g in geoids
                if not isinstance(g, str) or len(g) != 11 or not g.startswith(TARGET_STATE_FIPS)
            ]
            if bad_geoids:
                raise AssertionError(f"{filename}: invalid census_tract_geoid values: {bad_geoids[:5]}")

        if "county_fips" in out_table.column_names:
            cfips = out_table["county_fips"].to_pylist()
            bad_cfips = [
                c for c in cfips
                if not isinstance(c, str) or len(c) != 5 or not c.startswith(TARGET_STATE_FIPS)
            ]
            if bad_cfips:
                raise AssertionError(f"{filename}: invalid county_fips values: {bad_cfips[:5]}")

    # 6. Cross-table FK integrity & expected NYC domain invariants
    acs = loaded["acs_tract_housing_tenure.parquet"]
    ev = loaded["court_eviction_filings.parquet"]
    c311 = loaded["municipal_311_housing_complaints.parquet"]
    bul = loaded["rental_relief_program_bulletins.parquet"]
    stat = loaded["municipal_housing_ordinance_statutes.parquet"]

    acs_tracts = set(acs["census_tract_geoid"].to_pylist())
    ev_tracts = set(ev["census_tract_geoid"].to_pylist())
    c311_tracts = set(c311["census_tract_geoid"].to_pylist())

    if ev_tracts - acs_tracts:
        raise AssertionError(f"Orphan tracts in court_eviction_filings: {ev_tracts - acs_tracts}")
    if c311_tracts - acs_tracts:
        raise AssertionError(f"Orphan tracts in municipal_311_housing_complaints: {c311_tracts - acs_tracts}")

    if acs.num_rows != 168:
        raise AssertionError(f"Expected 168 NYC tracts, got {acs.num_rows}")
    if ev.num_rows != 4 * acs.num_rows or len(set(ev["reporting_quarter"].to_pylist())) != 4:
        raise AssertionError(f"Expected 672 quarterly eviction rows across 4 quarters, got {ev.num_rows}")
    if c311.num_rows != 174:
        raise AssertionError(f"Expected 174 NYC 311 rows, got {c311.num_rows}")

    c_dict = c311.to_pydict()
    decoys = [
        (rid, ptype, status, cdate)
        for rid, ptype, status, cdate in zip(
            c_dict["request_id"],
            c_dict["property_type"],
            c_dict["inspection_status"],
            c_dict["closed_date"],
        )
        if rid.startswith("DECOY-")
    ]
    open_real_res = [
        rid
        for rid, ptype, cdate in zip(
            c_dict["request_id"], c_dict["property_type"], c_dict["closed_date"]
        )
        if not rid.startswith("DECOY-") and ptype == "Residential" and cdate is None
    ]
    if len(decoys) != 9:
        raise AssertionError(f"Expected 9 DECOY-* cases, got {len(decoys)}")
    if len(open_real_res) != 165:
        raise AssertionError(f"Expected 165 open real residential 311 cases, got {len(open_real_res)}")

    hab_flags = bul["requires_open_habitability_case"].to_pylist()
    if bul.num_rows != 4 or sum(bool(x) for x in hab_flags) != 2:
        raise AssertionError(f"Unexpected NYC bulletin mix: rows={bul.num_rows}, hab={hab_flags}")
    if stat.num_rows != 3:
        raise AssertionError(f"Expected 3 NYC statutes, got {stat.num_rows}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src-dir", type=Path, default=DEFAULT_SRC_DIR, help="Source data/ directory")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output data_nyc/ directory")
    args = parser.parse_args()

    summary = slice_tables(args.src_dir, args.out_dir, metro=TARGET_METRO)
    verify_nyc_slice(args.src_dir, args.out_dir)

    total_src_rows = sum(r["src_rows"] for r in summary)
    total_out_rows = sum(r["out_rows"] for r in summary)
    total_src_bytes = sum(r["src_bytes"] for r in summary)
    total_out_bytes = sum(r["out_bytes"] for r in summary)

    print(f"Sliced metro_area == {TARGET_METRO!r}: {args.src_dir} -> {args.out_dir}\n")
    print(f"{'File':<46} {'Rows (6m -> NYC)':>18} {'Bytes (6m -> NYC)':>24} {'Codec':>7}")
    print("-" * 99)
    for r in summary:
        rows_str = f"{r['src_rows']:,} -> {r['out_rows']:,}"
        bytes_str = f"{r['src_bytes']:,} -> {r['out_bytes']:,}"
        print(f"{r['filename']:<46} {rows_str:>18} {bytes_str:>24} {r['compression']:>7}")
    print("-" * 99)
    tot_rows_str = f"{total_src_rows:,} -> {total_out_rows:,}"
    tot_bytes_str = f"{total_src_bytes:,} -> {total_out_bytes:,}"
    pct_saved = (1.0 - total_out_bytes / total_src_bytes) * 100.0
    print(f"{'TOTAL':<46} {tot_rows_str:>18} {tot_bytes_str:>24} (-{pct_saved:.1f}%)")
    print("\nAll schema, GeoParquet metadata, primary-key, FIPS, and foreign-key checks PASSED.")


if __name__ == "__main__":
    main()
