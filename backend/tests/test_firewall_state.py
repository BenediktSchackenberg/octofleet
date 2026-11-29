"""A node's firewall state for the compliance summary: on if any profile is on, off only if every
profile is known to be off; a profile the Windows agent could not read (null) is unknown, not off."""

import unittest

from routers.baselines import firewall_enabled


class FirewallEnabledTests(unittest.TestCase):
    def test_any_profile_on(self):
        self.assertIs(firewall_enabled([{"name": "Domain", "enabled": True}, {"name": "Public", "enabled": False}]), True)

    def test_off_only_when_every_profile_is_known_off(self):
        self.assertIs(firewall_enabled([{"name": "Domain", "enabled": False}, {"name": "Public", "enabled": False}]), False)
        self.assertIsNone(firewall_enabled([{"name": "Domain", "enabled": False}, {"name": "Public", "enabled": None}]))

    def test_no_data_and_older_map(self):
        self.assertIsNone(firewall_enabled(None))
        self.assertIsNone(firewall_enabled([]))
        self.assertIs(firewall_enabled({"Domain": {"enabled": True}}), True)


if __name__ == "__main__":
    unittest.main()
