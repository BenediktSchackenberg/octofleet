"""The performance data interval when nobody watches the live view (monitoring_defaults): the node's
monitoring profile (sampling.performance_seconds), else the fleet default, else 300 s; validated, and
looked up at most once a minute per node."""

import unittest
from unittest.mock import AsyncMock, patch

import agent_wait
import monitoring_defaults as md


class PerformanceSecondsTests(unittest.TestCase):
    def test_profile_then_default_then_five_minutes(self):
        self.assertEqual(md.performance_seconds({"performance_seconds": 10}, {"performance_seconds": 60}), 10)
        self.assertEqual(md.performance_seconds({}, {"performance_seconds": 60}), 60)
        self.assertEqual(md.performance_seconds(None, None), 300)
        self.assertEqual(md.performance_seconds('{"performance_seconds": 30}', "{}"), 30)  # stored as JSON text
        # out of range or not a whole number: ignored
        self.assertEqual(md.performance_seconds({"performance_seconds": 2}, {"performance_seconds": True}), 300)

    def test_validation(self):
        self.assertIsNone(md.validate_sampling(None))
        self.assertIsNone(md.validate_sampling({"performance_seconds": 10}))
        self.assertIsNone(md.validate_sampling({}))
        for bad in ({"performance_seconds": 5}, {"performance_seconds": 4000}, {"performance_seconds": "60"},
                    {"performance_seconds": 1.5}, {"performance_seconds": True}, "60"):
            self.assertIsNotNone(md.validate_sampling(bad), bad)


class IntervalCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_lookup_per_node_and_minute(self):
        md._interval_cache.clear()
        conn = AsyncMock()
        clock = [1000.0]
        with patch.object(md, "effective_profile", AsyncMock(return_value={"sampling": {"performance_seconds": 15}})) as profile, \
                patch.object(md, "get_default_sampling", AsyncMock(return_value={})):
            self.assertEqual(await md.performance_interval(conn, "SRV-1", clock=lambda: clock[0]), 15)
            clock[0] += 30
            self.assertEqual(await md.performance_interval(conn, "SRV-1", clock=lambda: clock[0]), 15)
            self.assertEqual(profile.await_count, 1)     # cached
            clock[0] += 31
            await md.performance_interval(conn, "SRV-1", clock=lambda: clock[0])
            self.assertEqual(profile.await_count, 2)     # a changed assignment applies within a minute


class WakeKindTests(unittest.TestCase):
    def test_live_and_deployments_can_wake_an_agent(self):
        self.assertIn("live", agent_wait.KINDS)
        self.assertIn("deployments", agent_wait.KINDS)


if __name__ == "__main__":
    unittest.main()
