"""Devices that are no longer found, on a real database: a probe row missed by n runs is "not seen recently" (out
of Needs action, no install), back online it starts from 0; the setting moves the threshold; neighbor rows are
missed while their reporter keeps reporting without them; the optional removal (never AD rows) is audited.
TEST_DATABASE_URL must permit CREATE DATABASE."""
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import asyncpg

import agentless_discovery
import client_push
import discovered
import discovered_systems
import discovery_classify
import discovery_fingerprint
import discovery_misses
import discovery_status
import os_eol
import oui
import push_keys
import push_trust

ADMIN = SimpleNamespace(id=None, username="admin")


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class Misses(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "misses_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=6)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (discovery_status, oui, os_eol, agentless_discovery, discovery_fingerprint, client_push, push_keys,
                       push_trust, discovered, discovered_systems, discovery_classify):
            await module.ensure_schema(self.pool)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovery_probe_settings SET enabled = true, rate = 2000, concurrency = 200")

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def probe_run(self, cidr, *answering):
        async def probe(address):
            return ("ssh", {"ssh": {"status": "banner", "banner": "SSH-2.0-OpenSSH_9.6"}}) if address in answering else None
        async with self.pool.acquire() as conn:
            job_id = await conn.fetchval("INSERT INTO discovery_probe_jobs (cidr, addresses) VALUES ($1, $2) RETURNING id",
                                         cidr, len(agentless_discovery.probe_hosts(cidr)))
            self.assertEqual((await agentless_discovery.claim_probe(conn, owner="t"))["id"], job_id)
        await agentless_discovery.run_probe(self.pool, job_id, cidr, resolve="no_resolver", probe=probe, owner="t")
        async with self.pool.acquire() as conn:
            return await conn.fetchval("SELECT stats::text FROM discovery_probe_jobs WHERE id = $1", job_id)

    async def row(self, ip):
        rows = (await discovered.list_discovered(source=None, os_name=None, ou=None, search=ip, kind=None, row=None,
                                                 include_ignored=False, include_stale=False, view="all", sort=None,
                                                 limit=50, offset=0, db=self.pool, _user=None))["rows"]
        return next(r for r in rows if r["ip"] == ip)

    async def names(self, view):
        rows = (await discovered.list_discovered(source=None, os_name=None, ou=None, search=None, kind=None, row=None,
                                                 include_ignored=False, include_stale=False, view=view, sort=None,
                                                 limit=200, offset=0, db=self.pool, _user=None))["rows"]
        return sorted(r["ip"] for r in rows)

    async def test_offline_missed_back_online_and_the_threshold_setting(self):
        await self.probe_run("10.90.0.0/29", "10.90.0.2", "10.90.0.3")
        self.assertEqual(await self.names("needs_action"), ["10.90.0.2", "10.90.0.3"])
        # 10.90.0.3 goes offline: one miss per run that asked its address
        for expected in (1, 2):
            await self.probe_run("10.90.0.0/29", "10.90.0.2")
            self.assertEqual((await self.row("10.90.0.3"))["misses"], expected)
            self.assertIn("10.90.0.3", await self.names("needs_action"))
        stats = await self.probe_run("10.90.0.0/29", "10.90.0.2")
        self.assertIn('"missed": 1', stats)
        row = await self.row("10.90.0.3")
        self.assertEqual((row["misses"], row["not_seen"]), (3, True))
        self.assertEqual(await self.names("needs_action"), ["10.90.0.2"])
        self.assertEqual(await self.names("not_seen"), ["10.90.0.3"])
        summary = (await discovered.discovered_summary(db=self.pool, _user=None))["views"]
        self.assertEqual(summary["not_seen"], 1)
        # no install or push for it; it stays in the list (All)
        with self.assertRaises(Exception) as refused:
            await discovered.install_request(uuid.UUID(row["id"]), discovered.InstallRequestBody(platform="linux"),
                                             SimpleNamespace(headers={"host": "octofleet.example.com"}, url=SimpleNamespace(scheme="https")),
                                             db=self.pool, user=ADMIN)
        self.assertIn("not seen recently", str(refused.exception.detail))
        self.assertIn("10.90.0.3", await self.names("all"))
        # a run that did not cover it counts nothing
        await self.probe_run("10.91.0.0/30")
        self.assertEqual((await self.row("10.90.0.3"))["misses"], 3)
        # the setting moves the threshold: 5 misses -> it needs action again
        await discovery_misses.set_miss_settings(discovery_misses.MissSettings(misses=5, neighborDays=7), db=self.pool, user=ADMIN)
        self.assertEqual(await self.names("needs_action"), ["10.90.0.2", "10.90.0.3"])
        # back online: the count starts from 0
        await self.probe_run("10.90.0.0/29", "10.90.0.2", "10.90.0.3")
        row = await self.row("10.90.0.3")
        self.assertEqual((row["misses"], row["not_seen"]), (0, False))
        async with self.pool.acquire() as conn:
            audit = await conn.fetchval("SELECT details::text FROM audit_log WHERE action = 'discovery_miss_settings.update'")
        self.assertIn('"misses": 5', audit)

    async def test_settings_are_validated(self):
        for bad in ({"misses": 0, "neighborDays": 7}, {"misses": 3, "neighborDays": 400}, {"misses": 3, "neighborDays": 7, "removeAfter": 0}):
            with self.assertRaises(Exception):
                discovery_misses.MissSettings(**bad)
        with self.assertRaises(Exception):  # removal before "not seen recently"
            await discovery_misses.set_miss_settings(discovery_misses.MissSettings(misses=5, neighborDays=7, removeAfter=2),
                                                     db=self.pool, user=ADMIN)
        self.assertEqual(await discovery_misses.get_miss_settings(db=self.pool, _user=None),
                         {"misses": 3, "neighborDays": 7, "removeAfter": None})

    async def test_neighbor_rows_are_missed_while_their_reporter_reports_without_them(self):
        node = "node-0001"
        agentless_discovery_enabled = agentless_discovery.neighbor_enabled

        async def enabled(conn, node_id):
            return True
        agentless_discovery.neighbor_enabled = enabled
        try:
            report = agentless_discovery.NeighborReport(nodeId=node, neighbors=[
                agentless_discovery.Neighbor(ip="10.92.0.5", mac="02:00:00:00:00:05", interface="eth0"),
                agentless_discovery.Neighbor(ip="10.92.0.6", mac="02:00:00:00:00:06", interface="eth0")])
            await agentless_discovery.report_neighbors(report, db=self.pool, _user=None)
            now = datetime.now(timezone.utc)
            async with self.pool.acquire() as conn:  # 10.92.0.6 was last reported 15 days ago; its reporter reported today
                await conn.execute("UPDATE discovery_hosts SET last_seen = $1 WHERE ip = '10.92.0.6'", now - timedelta(days=15))
                # an agent that stopped reporting altogether: its rows are not missed (no evidence)
                await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, mac, ip, details, last_seen)
                                      VALUES ('neighbor:020000000007', 'neighbor', '020000000007', '10.92.0.7',
                                              '{"reportingNode": "node-gone"}', $1)""", now - timedelta(days=30))
            await discovery_misses.mark_neighbor_misses(self.pool)
            self.assertEqual(((await self.row("10.92.0.6"))["misses"], (await self.row("10.92.0.6"))["not_seen"]), (2, True))
            self.assertEqual((await self.row("10.92.0.5"))["misses"], 0)
            self.assertEqual((await self.row("10.92.0.7"))["misses"], 0)
            self.assertEqual(await self.names("not_seen"), ["10.92.0.6"])
            # reported again: from 0
            await agentless_discovery.report_neighbors(report, db=self.pool, _user=None)
            self.assertEqual((await self.row("10.92.0.6"))["misses"], 0)
            await discovery_misses.mark_neighbor_misses(self.pool)
            self.assertEqual((await self.row("10.92.0.6"))["misses"], 0)
        finally:
            agentless_discovery.neighbor_enabled = agentless_discovery_enabled

    async def test_the_optional_removal_is_off_by_default_audited_and_never_for_ad_rows(self):
        await self.probe_run("10.93.0.0/30", "10.93.0.1", "10.93.0.2")
        async with self.pool.acquire() as conn:  # an AD row with misses (it cannot get any) must never go
            await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, hostname, ip, misses)
                                  VALUES ('ad:test', 'ad', 'PC-0301', '10.93.0.2', 9)""")
        for _ in range(4):
            await self.probe_run("10.93.0.0/30", "10.93.0.1")
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT misses FROM discovery_hosts WHERE identity_key = 'probe:10.93.0.2'"), 4)
        # switched on: the next run removes it, counts it and audits the count
        await discovery_misses.set_miss_settings(discovery_misses.MissSettings(misses=3, neighborDays=7, removeAfter=4),
                                                 db=self.pool, user=ADMIN)
        stats = await self.probe_run("10.93.0.0/30", "10.93.0.1")
        self.assertIn('"removed": 1', stats)
        async with self.pool.acquire() as conn:
            self.assertIsNone(await conn.fetchval("SELECT 1 FROM discovery_hosts WHERE identity_key = 'probe:10.93.0.2'"))
            self.assertEqual(await conn.fetchval("SELECT 1 FROM discovery_hosts WHERE identity_key = 'ad:test'"), 1)
            self.assertIsNotNone(await conn.fetchval("SELECT 1 FROM discovery_hosts WHERE identity_key = 'probe:10.93.0.1'"))
            audit = await conn.fetchval("SELECT details::text FROM audit_log WHERE action = 'discovered.remove_missed'")
        self.assertIn('"removed": 1', audit)
        self.assertNotIn("10.93.0.2", audit)
