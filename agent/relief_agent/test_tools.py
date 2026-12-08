import unittest

from tools import screen_relief_eligibility


class TestReliefEligibility(unittest.TestCase):

    def test_valid_habitability_evidence(self):
        result = screen_relief_eligibility(
            "yes", "verified", True, True
        )
        self.assertEqual(
            result["status"], "Potential match"
        )

    def test_missing_habitability_evidence(self):
        result = screen_relief_eligibility(
            "yes", "missing", True, True
        )
        self.assertEqual(
            result["status"], "Needs more information"
        )

    def test_general_rent_relief(self):
        result = screen_relief_eligibility(
            "yes", "missing", True, False
        )
        self.assertEqual(
            result["status"], "Potential match"
        )

    def test_commercial_tenant(self):
        result = screen_relief_eligibility(
            "no", "verified", True, True
        )
        self.assertEqual(
            result["status"], "Does not match"
        )

    def test_unknown_tenant_status(self):
        result = screen_relief_eligibility(
            "unknown", "unknown", True, True
        )
        self.assertEqual(
            result["status"], "Needs more information"
        )


if __name__ == "__main__":
    unittest.main()