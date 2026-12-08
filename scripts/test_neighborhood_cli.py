#!/usr/bin/env python3
"""Local CLI tester for the NYC Neighborhood & Proximity Subagent tools.

Usage:
    python scripts/test_neighborhood_cli.py "231 Echo Place Apt 4B, Bronx"
    python scripts/test_neighborhood_cli.py "Flatbush" --borough Brooklyn
    python scripts/test_neighborhood_cli.py "St. George-New Brighton"
    python scripts/test_neighborhood_cli.py "40.8497, -73.9045"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent.tools.neighborhood_proximity import (  # noqa: E402
    get_neighborhood_and_proximity_report,
    resolve_nyc_address,
)


def main():
    parser = argparse.ArgumentParser(description="Test NYC address -> neighborhood & proximity report locally.")
    parser.add_argument("query", help="NYC street address, 100-block, neighborhood name, or 'lat, lon'")
    parser.add_argument("--borough", default="", help="Optional borough filter (Bronx, Brooklyn, Manhattan, Queens, Staten Island)")
    parser.add_argument("--radius", type=int, default=120, help="Same-block radius in meters (default: 120)")
    parser.add_argument("--wider", type=int, default=400, help="Wider neighborhood radius in meters (default: 400)")
    args = parser.parse_args()

    resolved = resolve_nyc_address(args.query, borough=args.borough)
    print("=== 1. ADDRESS RESOLUTION (PII-COARSENED) ===")
    print(json.dumps(resolved, indent=2))
    if resolved.get("status") != "resolved":
        sys.exit(1)

    report = get_neighborhood_and_proximity_report(
        resolved["latitude"],
        resolved["longitude"],
        radius_m=args.radius,
        wider_radius_m=args.wider,
        coarsened_label=resolved.get("coarsened_query", ""),
    )
    print("\n=== 2. NEIGHBORHOOD & PROXIMITY REPORT ===")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
