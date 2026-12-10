"""Stale findings of versions no node has are deleted after a fleet scan, in id ranges, keeping the
ones a remediation job points at; after a purge that removed most of the table it is compacted once."""

import asyncio
import inspect
import unittest

import vulnerability
from vulnerability import STALE_PURGE_BATCH, STALE_PURGE_SQL, purge_stale_findings


class FakeConn:
    def __init__(self, low, high, total, deleted_per_batch):
        self.low, self.high, self.total = low, high, total
        self.deleted_per_batch = deleted_per_batch
        self.ranges, self.statements = [], []

    async def fetchrow(self, sql, *args):
        return (self.low, self.high)

    async def fetchval(self, sql, *args):
        return self.total

    async def execute(self, sql, *args):
        self.statements.append(sql)
        if sql is STALE_PURGE_SQL:
            self.ranges.append(args)
            return f"DELETE {self.deleted_per_batch}"
        return "VACUUM"


class StalePurgeTest(unittest.TestCase):
    def test_id_ranges_and_one_compaction_after_a_large_purge(self):
        conn = FakeConn(low=10, high=10 + 3 * STALE_PURGE_BATCH, total=3_600_000, deleted_per_batch=900_000)
        result = asyncio.run(purge_stale_findings(conn))
        self.assertEqual(conn.ranges[0], (10, 10 + STALE_PURGE_BATCH))
        self.assertEqual(len(conn.ranges), 4)                     # ranges cover low..high
        self.assertEqual(conn.ranges[-1][1] - conn.ranges[-1][0], STALE_PURGE_BATCH)
        self.assertEqual(result["deleted"], 3_600_000)
        self.assertTrue(result["compacted"])
        self.assertIn("VACUUM (FULL, ANALYZE) vulnerabilities", conn.statements)

    def test_a_small_purge_is_not_compacted(self):
        conn = FakeConn(low=1, high=50, total=400_000, deleted_per_batch=2_000)
        result = asyncio.run(purge_stale_findings(conn))
        self.assertEqual(result["deleted"], 2_000)
        self.assertFalse(result["compacted"])
        self.assertFalse(any("VACUUM" in s for s in conn.statements))

    def test_nothing_stale(self):
        conn = FakeConn(low=None, high=None, total=0, deleted_per_batch=0)
        self.assertEqual(asyncio.run(purge_stale_findings(conn))["deleted"], 0)
        self.assertEqual(conn.ranges, [])

    def test_what_is_kept(self):
        sql = " ".join(STALE_PURGE_SQL.split())
        self.assertIn("v.match_source = 'stale'", sql)
        self.assertIn("NOT EXISTS (SELECT 1 FROM software_current s WHERE s.name = v.software_name AND s.version = v.software_version)", sql)
        # the findings remediation jobs point at, as one hashed set
        self.assertIn("v.id NOT IN (SELECT r.vulnerability_id FROM remediation_jobs r WHERE r.vulnerability_id IS NOT NULL", sql)
        self.assertIn("unnest(r.vulnerability_ids)", sql)

    def test_only_after_a_fleet_scan(self):
        # not after a node scan, nor after the re-check of the versions changed data touches (only_versions)
        source = inspect.getsource(vulnerability.VulnerabilityScanner._scan_all_nodes)
        guard = source.index("if self.node_id is None and self.only_versions is None:")
        self.assertLess(guard, source.index("purge_stale_findings(conn)"))


if __name__ == "__main__":
    unittest.main()
