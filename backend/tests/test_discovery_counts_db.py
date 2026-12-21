"""R6-13: neighbor report and PXE counters on a real database. Repeated reports of the same neighbors are the same
devices (the card said "46,456 neighbors from 1,543 reports" in a network of 112 devices); the last 24 hours come
from hourly buckets; nothing is written per report - flush() writes once per method. TEST_DATABASE_URL must permit
CREATE DATABASE."""
import json
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import asyncpg

import agentless_discovery
import client_push
import discovered
import discovery_classify
import discovery_fingerprint
import discovery_status
import os_eol
import oui
import push_keys
import push_trust


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class Counts(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "counts_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=4)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (oui, os_eol, agentless_discovery, discovery_fingerprint, client_push, push_keys, push_trust, discovered,
                       discovery_classify, discovery_status):
            await module.ensure_schema(self.pool)
        discovery_status._pending.clear()
        discovery_status._pending_at.clear()

        async def enabled(conn, node_id):
            return True
        patch = mock.patch.object(agentless_discovery, "neighbor_enabled", enabled)
        patch.start()
        self.addCleanup(patch.stop)

    async def asyncTearDown(self):
        discovery_status._pending.clear()
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def report(self, node, macs):
        body = agentless_discovery.NeighborReport(nodeId=node, neighbors=[
            agentless_discovery.Neighbor(ip=f"10.93.0.{i}", mac=f"02:00:00:00:00:{i:02x}", interface="eth0") for i in macs]
            + [agentless_discovery.Neighbor(ip="10.93.0.255", mac="ff:ff:ff:ff:ff:ff", interface="eth0")])  # filtered
        await agentless_discovery.report_neighbors(body, db=self.pool, _user=None)

    async def neighbor(self):
        status = await discovery_status.discovery_status(db=self.pool, _user=None)
        return next(m for m in status["methods"] if m["method"] == "neighbor")

    async def test_repeated_reports_of_the_same_neighbors_stay_the_same_devices(self):
        for _ in range(20):  # two agents, each re-lists its neighbors every report; 5 are seen by both
            await self.report("node-a", range(1, 31))
            await self.report("node-b", range(26, 41))
        async with self.pool.acquire() as conn:  # nothing written per report
            self.assertIsNone(await conn.fetchval("SELECT counts FROM discovery_method_status WHERE method = 'neighbor'"))
        item = await self.neighbor()  # reading the status writes this process's counts first
        self.assertEqual((item["live"]["devices"], item["live"]["agents"]), (40, 2))
        window = item["live"]["window"]
        self.assertEqual((window["reports"], window["saved"]), (40, 20 * 30 + 20 * 15))
        self.assertEqual(sum(v for k, v in window.items() if k.startswith("filtered_")), 40)  # one broadcast per report
        self.assertEqual(item["live"]["windowHours"], 24)
        self.assertEqual(item["counts"]["reports"], 40)  # lifetime: processed entries, labelled as such on the page
        self.assertIsNotNone(item["countsSince"])

    async def test_the_window_counts_only_the_last_24_hours(self):
        await self.report("node-a", range(1, 4))
        await discovery_status.flush(self.pool)
        async with self.pool.acquire() as conn:  # an old bucket (two days ago) and one beyond the kept days
            for hours, reports in ((48, 500), (24 * 9, 900)):
                await conn.execute("""INSERT INTO discovery_method_counts (method, hour, counts) VALUES
                                      ('neighbor', date_trunc('hour', now()) - make_interval(hours => $1), $2::jsonb)""",
                                   hours, json.dumps({"reports": reports}))
        item = await self.neighbor()
        self.assertEqual(item["live"]["window"]["reports"], 1)
        discovery_status._last_flush = datetime.min.replace(tzinfo=timezone.utc)  # the hourly clean-up is due
        await self.report("node-a", range(1, 4))
        await discovery_status.flush(self.pool)
        async with self.pool.acquire() as conn:
            hours = await conn.fetch("SELECT now() - hour AS age FROM discovery_method_counts WHERE method = 'neighbor'")
        self.assertTrue(all(row["age"] < timedelta(days=discovery_status.KEEP_DAYS) for row in hours))
        self.assertEqual(len(hours), 2)  # this hour and two days ago

    async def test_the_window_says_since_when_until_a_day_is_counted(self):
        # R7-2: right after the upgrade that added the buckets the card said "Last 24 h: 148 reports" for the hour
        # since the deploy. Until a whole day is counted the window says since when; a restart does not move it.
        await self.report("node-a", range(1, 4))
        item = await self.neighbor()
        since = item["live"]["windowSince"]
        self.assertIsNotNone(since)
        self.assertLess(datetime.now(timezone.utc) - since, timedelta(minutes=5))
        await discovery_status.ensure_schema(self.pool)  # a restart
        self.assertEqual((await self.neighbor())["live"]["windowSince"], since)
        async with self.pool.acquire() as conn:  # a day later: the whole window is counted
            await conn.execute("UPDATE discovery_counts_started SET started_at = now() - interval '25 hours'")
        self.assertIsNone((await self.neighbor())["live"]["windowSince"])
        # a database that already had buckets before this row existed (the -236 deploy): its first bucket's hour
        async with self.pool.acquire() as conn:
            await conn.execute("DROP TABLE discovery_counts_started")
            await conn.execute("""INSERT INTO discovery_method_counts (method, hour, counts)
                                  VALUES ('neighbor', date_trunc('hour', now()) - interval '3 hours', '{"reports": 5}')""")
            first = await conn.fetchval("SELECT min(hour) FROM discovery_method_counts")
        await discovery_status.ensure_schema(self.pool)
        item = await self.neighbor()
        self.assertEqual(item["live"]["windowSince"], first)
        self.assertEqual(item["live"]["window"]["reports"], 6)

    async def test_flush_writes_once_per_method_and_keeps_counts_on_failure(self):
        for _ in range(100):
            await discovery_status.bump(None, "neighbor", reports=1, saved=3)
        await discovery_status.bump(None, "pxe", registrations=1, new=1)
        self.assertEqual(await discovery_status.flush(self.pool), 2)
        self.assertEqual(await discovery_status.flush(self.pool), 0)  # nothing pending
        async with self.pool.acquire() as conn:
            counts = await conn.fetchval("SELECT counts FROM discovery_method_status WHERE method = 'neighbor'")
            self.assertEqual(json.loads(counts), {"reports": 100, "saved": 300})
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM discovery_method_counts"), 2)

        await discovery_status.bump(None, "neighbor", reports=5)
        broken = mock.Mock(acquire=mock.Mock(side_effect=ConnectionError("database restarting")))
        with self.assertRaises(ConnectionError):
            await discovery_status.flush(broken)
        await discovery_status.bump(None, "neighbor", reports=1)  # arrives meanwhile
        await discovery_status.flush(self.pool)  # the failed flush's counts are not lost
        async with self.pool.acquire() as conn:
            counts = json.loads(await conn.fetchval("SELECT counts FROM discovery_method_status WHERE method = 'neighbor'"))
        self.assertEqual(counts["reports"], 106)

    async def test_a_failure_after_the_last_counted_event_stays_a_failure(self):
        # dep236: flush() writes up to a minute late; it set ok = true from a registration counted BEFORE a refused one,
        # so Settings showed PXE as fine (API test_pxe_registration_failure_is_named_until_the_next_good_one failed)
        async def pxe():
            status = await discovery_status.discovery_status(db=self.pool, _user=None)
            return next(m for m in status["methods"] if m["method"] == "pxe")
        async with self.pool.acquire() as conn:
            await discovery_status.bump(conn, "pxe", registrations=1)
            ok_at = discovery_status._pending_at["pxe"]
            await discovery_status.record(conn, "pxe", merge=True, error="a registration without mac_address was refused")
        failed = await pxe()  # the read flushes the earlier registration
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["counts"]["registrations"], 1)
        self.assertIn("without mac_address", failed["lastError"])
        self.assertLess(failed["lastOkAt"], failed["lastErrorAt"])
        async with self.pool.acquire() as conn:
            await discovery_status.bump(conn, "pxe", registrations=1)
        good = await pxe()  # a registration after the failure: fine again, the error text kept
        self.assertTrue(good["ok"])
        self.assertEqual(good["counts"]["registrations"], 2)
        self.assertGreater(good["lastOkAt"], ok_at)
        self.assertIn("without mac_address", good["lastError"])
        # a flush of an older event never moves last_ok_at back
        async with self.pool.acquire() as conn:
            await discovery_status.bump(conn, "pxe", registrations=1)
        discovery_status._pending_at["pxe"] = ok_at
        self.assertEqual((await pxe())["lastOkAt"], good["lastOkAt"])

    async def test_pxe_says_its_devices_and_the_last_day(self):
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, mac) VALUES
                                  ('pxe:020000000001', 'pxe', '020000000001'), ('pxe:020000000002', 'pxe', '020000000002')""")
        for _ in range(3):
            await discovery_status.bump(None, "pxe", registrations=1)
        status = await discovery_status.discovery_status(db=self.pool, _user=None)
        pxe = next(m for m in status["methods"] if m["method"] == "pxe")
        self.assertEqual((pxe["live"]["devices"], pxe["live"]["window"]["registrations"]), (2, 3))
        self.assertNotIn("agents", pxe["live"])
