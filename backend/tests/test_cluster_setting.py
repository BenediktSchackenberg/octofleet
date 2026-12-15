"""Settings -> Failover clusters (auto / on / off): the mode, when Fleet -> Clusters is shown, the agents' detail switch,
and a broken stored value falling back to auto."""
import asyncio
import json
import unittest

import cluster_setting


class _Conn:
    def __init__(self, raw):
        self.raw = raw

    async def fetchval(self, sql, *args):
        return self.raw


class _Pool:
    def __init__(self, raw):
        self.conn = _Conn(raw)

    def acquire(self):
        pool = self

        class _Ctx:
            async def __aenter__(self):
                return pool.conn

            async def __aexit__(self, *exc):
                return False
        return _Ctx()


class ClusterSettingTests(unittest.TestCase):
    def tearDown(self):
        cluster_setting.apply(cluster_setting.DEFAULT)

    def test_validate(self):
        for mode in ("auto", "on", "off"):
            self.assertEqual(cluster_setting.validate({"mode": mode}), mode)
        for bad in ({"mode": "maybe"}, {}, None, "off", {"mode": True}):
            with self.assertRaises(ValueError):
                cluster_setting.validate(bad)

    def test_shown(self):
        self.assertFalse(cluster_setting.shown("auto", False))
        self.assertTrue(cluster_setting.shown("auto", True))
        self.assertTrue(cluster_setting.shown("on", False))
        self.assertFalse(cluster_setting.shown("off", True))

    def test_detail_only_off_stops_it(self):
        self.assertEqual(cluster_setting.current(), "auto")
        self.assertTrue(cluster_setting.detail())
        cluster_setting.apply("on")
        self.assertTrue(cluster_setting.detail())
        cluster_setting.apply("off")
        self.assertFalse(cluster_setting.detail())

    def test_load(self):
        self.assertEqual(asyncio.run(cluster_setting.load(_Pool(json.dumps({"mode": "off"})))), "off")
        self.assertFalse(cluster_setting.detail())
        self.assertEqual(asyncio.run(cluster_setting.load(_Pool(None))), "auto")
        self.assertEqual(asyncio.run(cluster_setting.load(_Pool("{broken"))), "auto")
        self.assertEqual(asyncio.run(cluster_setting.load(_Pool(json.dumps({"mode": "sometimes"})))), "auto")


if __name__ == "__main__":
    unittest.main()
