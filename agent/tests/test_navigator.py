"""Unit tests for shared guardrails, Track 2 relief eligibility, schemas, and BigQuery tools."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

AGENT_DIR = Path(__file__).resolve().parents[1]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

# Allow testing in environments without google-cloud-bigquery or google-adk installed.
if "google.cloud.bigquery" not in sys.modules:
    google_mod = sys.modules.setdefault("google", types.ModuleType("google"))
    cloud_mod = sys.modules.setdefault("google.cloud", types.ModuleType("google.cloud"))
    bq_mod = types.ModuleType("google.cloud.bigquery")
    bq_mod.Client = MagicMock
    bq_mod.QueryJobConfig = MagicMock
    bq_mod.ScalarQueryParameter = MagicMock
    bq_mod.ArrayQueryParameter = MagicMock
    bq_mod.Row = dict
    cloud_mod.bigquery = bq_mod
    google_mod.cloud = cloud_mod
    sys.modules["google.cloud.bigquery"] = bq_mod

if "google.adk" not in sys.modules:
    google_mod = sys.modules.setdefault("google", types.ModuleType("google"))
    adk_mod = types.ModuleType("google.adk")
    agents_mod = types.ModuleType("google.adk.agents")
    agents_mod.LlmAgent = MagicMock
    agents_mod.SequentialAgent = MagicMock
    tools_mod = types.ModuleType("google.adk.tools")
    agent_tool_mod = types.ModuleType("google.adk.tools.agent_tool")
    agent_tool_mod.AgentTool = MagicMock
    adk_mod.agents = agents_mod
    adk_mod.tools = tools_mod
    tools_mod.agent_tool = agent_tool_mod
    google_mod.adk = adk_mod
    sys.modules["google.adk"] = adk_mod
    sys.modules["google.adk.agents"] = agents_mod
    sys.modules["google.adk.tools"] = tools_mod
    sys.modules["google.adk.tools.agent_tool"] = agent_tool_mod

from housing_navigator.schemas import (  # noqa: E402
    CorroboratedComplaint,
    NavigatorResponse,
    TriageDetails,
)
from housing_navigator import tools  # noqa: E402
from housing_navigator.validation import (  # noqa: E402
    classify_complaint_exclusion,
    normalize_geoid,
    screen_relief_program_eligibility,
    scrub_public_311_text,
    validate_navigator_response,
)


class _FakeRow(dict):
    def keys(self):
        return super().keys()


class TestValidationGuardrails(unittest.TestCase):
    def test_normalize_geoid_preserves_11_chars(self):
        self.assertEqual(normalize_geoid("6075010800"), "06075010800")
        self.assertEqual(normalize_geoid("36005000100"), "36005000100")
        self.assertEqual(normalize_geoid(""), "")

    def test_classify_complaint_exclusion_rejects_decoys_commercial_closed_no_violation(self):
        self.assertIn(
            "DECOY-*",
            classify_complaint_exclusion(
                {
                    "request_id": "DECOY-01",
                    "property_type": "Residential",
                    "inspection_status": "Open",
                    "closed_date": None,
                }
            ),
        )
        self.assertIn(
            "Non-residential",
            classify_complaint_exclusion(
                {
                    "request_id": "NYC-123",
                    "property_type": "Commercial",
                    "inspection_status": "Open - Notice Issued",
                    "closed_date": None,
                }
            ),
        )
        self.assertIn(
            "Case closed",
            classify_complaint_exclusion(
                {
                    "request_id": "NYC-124",
                    "property_type": "Residential",
                    "inspection_status": "Closed - Abated",
                    "closed_date": "2026-10-01",
                }
            ),
        )
        self.assertIn(
            "No violation",
            classify_complaint_exclusion(
                {
                    "request_id": "NYC-125",
                    "property_type": "Residential",
                    "inspection_status": "Open - No Violation",
                    "closed_date": None,
                }
            ),
        )
        self.assertIsNone(
            classify_complaint_exclusion(
                {
                    "request_id": "NYC-126",
                    "property_type": "Residential",
                    "inspection_status": "Open - HPD Class Violation",
                    "closed_date": None,
                }
            )
        )

    def test_scrub_public_311_text_removes_pii(self):
        raw = "My name is Jane Doe, apt 4B, call 212-555-0199 or jane@example.com."
        scrubbed = scrub_public_311_text(raw)
        self.assertNotIn("Jane Doe", scrubbed)
        self.assertNotIn("4B", scrubbed)
        self.assertNotIn("212-555-0199", scrubbed)
        self.assertNotIn("jane@example.com", scrubbed)

    def test_track2_relief_screening_statuses(self):
        self.assertEqual(
            screen_relief_program_eligibility(
                residential_status="yes",
                habitability_evidence="verified",
                residential_tenants_only=True,
                requires_open_habitability_case=True,
            )["status"],
            "Potential match",
        )
        self.assertEqual(
            screen_relief_program_eligibility(
                residential_status="yes",
                habitability_evidence="missing",
                residential_tenants_only=True,
                requires_open_habitability_case=True,
            )["status"],
            "Needs more information",
        )
        self.assertEqual(
            screen_relief_program_eligibility(
                residential_status="yes",
                habitability_evidence="missing",
                residential_tenants_only=True,
                requires_open_habitability_case=False,
            )["status"],
            "Potential match",
        )
        self.assertEqual(
            screen_relief_program_eligibility(
                residential_status="no",
                habitability_evidence="verified",
                residential_tenants_only=True,
                requires_open_habitability_case=True,
            )["status"],
            "Does not match",
        )
        # Never assume missing income when bulletin mentions income/FPL
        res = screen_relief_program_eligibility(
            residential_status="yes",
            habitability_evidence="verified",
            residential_tenants_only=True,
            requires_open_habitability_case=False,
            household_size=None,
            annual_income_usd=None,
            raw_bulletin_text="Must be below 200% FPL income limit.",
        )
        self.assertEqual(res["status"], "Needs more information")
        self.assertEqual(len(res["missing_information"]), 2)

    def test_validate_navigator_response_blocks_decoy_in_corroborated(self):
        bad = NavigatorResponse(
            mode="triage_summary",
            metro_area="New York",
            summary_for_paralegal="Summary.",
            details=TriageDetails(
                corroborated_311=[
                    CorroboratedComplaint(
                        request_id="DECOY-01",
                        block_address="100 Example Way",
                        census_tract_geoid="36005000100",
                        raw_complaint_type="HEAT",
                        inspection_status="Open",
                        narrative_excerpt="Test",
                    )
                ]
            ),
        )
        with self.assertRaises(ValueError):
            validate_navigator_response(bad)


class TestBigQueryToolsMocked(unittest.TestCase):
    def setUp(self):
        self.env_patch = patch.dict(os.environ, {"GOOGLE_CLOUD_PROJECT": "test-proj"})
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()

    def test_evaluate_rental_relief_eligibility(self):
        fake_bulletins = [
            _FakeRow(
                bulletin_id="BUL-NY-01",
                metro_area="New York",
                service_region="NYC",
                program_name="HRA One Shot Deal",
                administering_agency="NYC HRA",
                funding_stream="Emergency",
                requires_open_habitability_case=False,
                residential_tenants_only=True,
                raw_bulletin_text="Emergency arrears grant for residential tenants.",
                intake_url="https://example.nyc.gov/oneshot",
                effective_date="2026-01-01",
                data_provenance="Public policy text",
            ),
            _FakeRow(
                bulletin_id="BUL-NY-02",
                metro_area="New York",
                service_region="NYC",
                program_name="Spiegel Habitability Defense",
                administering_agency="NYC HPD",
                funding_stream="Legal",
                requires_open_habitability_case=True,
                residential_tenants_only=True,
                raw_bulletin_text="Requires verified open habitability case.",
                intake_url="https://example.nyc.gov/spiegel",
                effective_date="2026-01-01",
                data_provenance="Public policy text",
            ),
        ]
        mock_client = MagicMock()
        mock_client.query.return_value.result.return_value = fake_bulletins

        with patch.object(tools, "_get_bq_client", return_value=mock_client):
            res = tools.evaluate_rental_relief_eligibility(
                residential_status="yes",
                habitability_evidence="missing",
            )

        self.assertEqual(len(res["potential_matches"]), 1)
        self.assertEqual(res["potential_matches"][0]["program_name"], "HRA One Shot Deal")
        self.assertEqual(len(res["needs_more_information"]), 1)
        self.assertEqual(
            res["needs_more_information"][0]["program_name"], "Spiegel Habitability Defense"
        )
        self.assertIn("general arrears", res["alternative_relief_guidance"].lower())

    def test_get_neighborhood_context_aggregates_quarters_and_excludes_audit(self):
        executed_sql: list[str] = []

        def fake_query(sql, job_config=None):
            executed_sql.append(sql)
            res = MagicMock()
            if "AS metro_severe_rent_burden_pct" in sql:
                res.result.return_value = [
                    _FakeRow(
                        total_tracts=168,
                        total_renter_units=437111,
                        metro_severe_rent_burden_pct=25.2,
                        metro_avg_median_rent_usd=1850.0,
                        metro_annual_filings_modeled=45471,
                        metro_avg_filings_per_tract_modeled=270.7,
                        metro_open_residential_311_total=165,
                    )
                ]
            elif "WHERE census_tract_geoid = @geoid" in sql:
                res.result.return_value = [
                    _FakeRow(
                        census_tract_geoid="36005000100",
                        county_name="Bronx County",
                        severe_rent_burden_pct=31.4,
                        annual_filings_total_modeled=320,
                        open_residential_311_count=5,
                    )
                ]
            elif "byod_hpd_open_bldg" in sql:
                raise RuntimeError("BYOD table not loaded in this test env")
            else:
                res.result.return_value = []
            return res

        mock_client = MagicMock()
        mock_client.query.side_effect = fake_query

        with patch.object(tools, "_get_bq_client", return_value=mock_client):
            out = tools.get_neighborhood_context(census_tract_geoid="36005000100")

        self.assertEqual(out["requested_tract_geoid"], "36005000100")
        self.assertIsNone(out["byod_insights"])
        self.assertIn("[Modeled]", out["data_provenance"]["court_eviction_filings"])
        # Verify 4-quarter pre-aggregation CTE and zero audit_* columns in non-audit queries
        core_sql = executed_sql[0]
        self.assertIn("WITH annual_filings AS", core_sql)
        self.assertIn("GROUP BY 1", core_sql)
        self.assertNotIn("audit_", core_sql)


if __name__ == "__main__":
    unittest.main()
