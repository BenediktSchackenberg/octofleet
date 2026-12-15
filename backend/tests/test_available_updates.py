"""The Windows node's available updates for the Updates tab; Defender signatures are marked."""
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from routers.patches import get_available_updates, is_definition_update


class AvailableUpdatesTests(unittest.IsolatedAsyncioTestCase):
    async def test_rows_with_definition_flag(self):
        conn = AsyncMock()
        found = datetime(2026, 11, 13, 9, 44, tzinfo=timezone.utc)
        conn.fetch.return_value = [
            {"kb_id": "KB2267602", "title": "Security Intelligence Update for Microsoft Defender Antivirus - KB2267602",
             "severity": "unknown", "category": "definition", "source": "wsus", "is_reboot_required": None,
             "discovered_at": found},
            {"kb_id": "KB5130001", "title": "2026-11 Cumulative Update for Microsoft server operating system",
             "severity": "critical", "category": "security", "source": "wsus", "is_reboot_required": True,
             "discovered_at": None},
        ]
        conn.fetchval.return_value = None
        conn.fetchrow.return_value = None  # no update search recorded (a mock row would carry a blocked automatic search)
        pool = MagicMock()
        pool.acquire.return_value.__aenter__.return_value = conn
        node = {"id": "6f1c2e4a-1111-4222-8333-944455556666", "node_id": "SRV-TEST"}
        default = {"include_drivers": True, "source": "default", "group": None}
        with patch("routers.patches.get_pool", return_value=pool), \
                patch("routers.patches.find_node", AsyncMock(return_value=node)) as find, \
                patch("routers.patches.update_settings.effective", AsyncMock(return_value=default)), \
                patch("routers.patches.update_comparison.read", AsyncMock(return_value=None)):
            result = await get_available_updates("SRV-TEST")
        defender, cumulative = result["updates"]
        self.assertTrue(defender["definition"])
        self.assertFalse(defender["is_reboot_required"])
        self.assertEqual(defender["discovered_at"], found.isoformat())
        self.assertFalse(cumulative["definition"])
        self.assertTrue(cumulative["is_reboot_required"])
        self.assertIsNone(cumulative["discovered_at"])
        self.assertEqual(find.call_args.args[1], "SRV-TEST")
        self.assertEqual(conn.fetch.call_args.args[1], node["id"])  # the list by the node's UUID
        self.assertEqual(result["drivers"], {"setting": default, "excluded_by_policy": False, "excluded": False, "this_time": False, "blocked": False,
                                             "access_policy": False, "policy_overridden": False, "wsus_offers_none": False})

    def test_definition_update_by_kb_or_title(self):
        self.assertTrue(is_definition_update("KB2267602", ""))
        self.assertTrue(is_definition_update(None, "Security Intelligence Update for Microsoft Defender Antivirus"))
        self.assertFalse(is_definition_update("KB4052623", "Update for Microsoft Defender Antivirus antimalware platform"))
        self.assertFalse(is_definition_update(None, None))


if __name__ == "__main__":
    unittest.main()
