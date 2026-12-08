"""Unit & integration tests for the NYC neighborhood & proximity subagent tools.

Runs completely locally against data_nyc/ and data_nyc_byod/ (zero GCP auth needed):
    python3 -m unittest tests/test_neighborhood_subagent.py -v
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

os.environ["A4I_BACKEND"] = "local"
os.environ["A4I_ALLOW_GEOSEARCH"] = "0"  # keep unit tests 100% deterministic & offline

from agent.tools.neighborhood_proximity import (  # noqa: E402
    EVIDENCE_BOUNDARY,
    coarsen_user_address,
    get_neighborhood_and_proximity_report,
    resolve_nyc_address,
)


class TestNeighborhoodSubagentTools(unittest.TestCase):
    def test_coarsen_strips_units_and_exact_house_numbers(self):
        out = coarsen_user_address("231 Echo Place Apt 4B, Bronx")
        self.assertEqual(out, "200 block of ECHO PLACE, Bronx")
        self.assertNotIn("4B", out)
        self.assertNotIn("231", out)

        q = coarsen_user_address("53-109 63 Street #2F, Queens")
        self.assertEqual(q, "53-00 block of 63 STREET, Queens")
        self.assertNotIn("109", q)
        self.assertNotIn("2F", q)

    def test_resolve_bronx_address_locally(self):
        res = resolve_nyc_address("231 Echo Place Apt 4B, Bronx")
        self.assertEqual(res["status"], "resolved")
        self.assertEqual(res["borough"], "Bronx")
        self.assertIsNotNone(res["nta2020"])
        self.assertNotIn("4B", res["coarsened_query"])
        self.assertNotIn("231", res["coarsened_query"])

    def test_resolve_brooklyn_and_staten_island_neighborhoods(self):
        bk = resolve_nyc_address("Flatbush", borough="Brooklyn")
        self.assertEqual(bk["status"], "resolved")
        self.assertEqual(bk["borough"], "Brooklyn")
        self.assertIn("Flatbush", bk["nta_label"])

        si = resolve_nyc_address("St. George-New Brighton", borough="Staten Island")
        self.assertEqual(si["status"], "resolved")
        self.assertEqual(si["borough"], "Staten Island")

    def test_proximity_report_pii_decoy_and_audit_guardrails(self):
        res = resolve_nyc_address("231 Echo Place, Bronx")
        report = get_neighborhood_and_proximity_report(
            res["latitude"], res["longitude"], coarsened_label=res["coarsened_query"], focus_mode="address"
        )

        self.assertEqual(report["backend"], "local_parquet")
        self.assertEqual(report["focus_mode"], "address")
        self.assertEqual(report["evidence_boundary"], EVIDENCE_BOUNDARY)
        # In address focus mode, general NTA-wide totals are omitted
        self.assertNotIn("hpd_buildings_with_open_viols", report["neighborhood"])
        self.assertGreater(report["same_block_proximity"]["hpd_buildings"], 0)
        self.assertGreaterEqual(
            report["wider_area_proximity"]["hpd_buildings"],
            report["same_block_proximity"]["hpd_buildings"],
        )
        # Top nearby violations list includes distance_m and coarsened block_address
        self.assertGreater(len(report["top_nearby_violations"]), 0)
        first = report["top_nearby_violations"][0]
        self.assertIn("distance_m", first)
        self.assertIn("block_address", first)
        self.assertIn("mode=address", report["map_url"])
        self.assertIn("nearby=", report["map_url"])

        # Verify zero DECOY-* IDs and zero audit_* keys anywhere in the payload
        serialized = json.dumps(report)
        self.assertNotIn("DECOY-", serialized)
        self.assertNotIn("audit_", serialized)

    def test_staten_island_report_has_live_hpd_buildings(self):
        si = resolve_nyc_address("St. George-New Brighton", borough="Staten Island")
        report = get_neighborhood_and_proximity_report(
            si["latitude"],
            si["longitude"],
            coarsened_label="231 Echo Place Apt 4B, Bronx",
            focus_mode="neighborhood",
        )
        self.assertEqual(report["neighborhood"]["borough"], "Staten Island")
        self.assertGreater(report["neighborhood"]["hpd_buildings_with_open_viols"], 0)
        self.assertIn("map_url", report)
        self.assertIn("pins=1", report["map_url"])
        self.assertIn("r1=120", report["map_url"])
        self.assertIn("r2=400", report["map_url"])
        self.assertNotIn("4B", report["map_url"])
        self.assertNotIn("231", report["map_url"])


if __name__ == "__main__":
    unittest.main()
