"""Update severity and category from the Windows agent: a driver has no MSRC severity (none is made up,
also not from older agents that sent "moderate" as their default); unknown values never reach
patch_catalog's checks (a 500 before)."""
import unittest

from routers.patches import DRIVER_SEVERITY_REPAIR, patch_category, patch_severity


class PatchSeverityTest(unittest.TestCase):
    def test_msrc_values(self):
        for value, expected in (("critical", "critical"), ("Important", "important"), (" moderate ", "moderate"), ("LOW", "low")):
            self.assertEqual(patch_severity({"severity": value, "category": "security"}), expected)

    def test_none_or_unknown_is_none(self):
        for value in (None, "", "Hoch", "unspecified", 3, ["critical"]):
            self.assertIsNone(patch_severity({"severity": value, "category": "security"}))
        self.assertIsNone(patch_severity({"category": "security"}), "an agent from 0.9.51 leaves a missing severity out")

    def test_driver_never_has_one(self):
        self.assertIsNone(patch_severity({"severity": "moderate", "category": "driver"}), "older agents' default")
        self.assertIsNone(patch_severity({"severity": "critical", "category": "driver"}))

    def test_category(self):
        for value in ("security", "feature", "driver"):
            self.assertEqual(patch_category({"category": value}), value)
        for value in (None, "update", "Driver", "", 1):
            self.assertEqual(patch_category({"category": value}), "security", value)

    def test_repair_only_touches_drivers(self):
        statements = [s.strip() for s in DRIVER_SEVERITY_REPAIR.strip().split(";") if s.strip()]
        self.assertEqual(len(statements), 2)
        for s in statements:
            self.assertIn("WHERE category = 'driver' AND severity IS NOT NULL", s)


if __name__ == "__main__":
    unittest.main()
