"""The discovery schedule on a real database: the neighbor report interval agents get with their policy.
TEST_DATABASE_URL must permit CREATE DATABASE."""
import os
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

import asyncpg

import agentless_discovery
import client_push
import discovery_classify
import discovery_fingerprint
import discovery_status
import os_eol
import oui
import push_keys

ADMIN = SimpleNamespace(id=None, username="admin")


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class DiscoverySchedule(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "dsched_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=4)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (discovery_status, oui, os_eol, agentless_discovery, discovery_fingerprint, client_push, push_keys,
                       discovery_classify):
            await module.ensure_schema(self.pool)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovery_probe_settings SET enabled = true")

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def test_the_report_interval_goes_to_the_agents_and_keeps_the_interface_patterns(self):
        policy = await agentless_discovery.neighbor_policy("node-01", db=self.pool, _user=None)
        self.assertEqual(policy["reportMinutes"], 60)  # the default, no row yet
        saved = await agentless_discovery.set_neighbor_settings(
            agentless_discovery.NeighborSettings(reportMinutes=30), db=self.pool, user=ADMIN)
        # the patterns were never set: still the defaults (also when they change in a later release)
        self.assertEqual(saved, {"skipInterfaces": list(agentless_discovery.discovery_junk.DEFAULT_SKIP_INTERFACES),
                                 "reportMinutes": 30})
        async with self.pool.acquire() as conn:
            self.assertIsNone(await conn.fetchval("SELECT skip_interfaces FROM discovery_neighbor_settings"))
        await agentless_discovery.set_neighbor_settings(
            agentless_discovery.NeighborSettings(skipInterfaces=["lab-*"]), db=self.pool, user=ADMIN)
        policy = await agentless_discovery.neighbor_policy("node-01", db=self.pool, _user=None)
        self.assertEqual((policy["skipInterfaces"], policy["reportMinutes"]), (["lab-*"], 30))
        with self.assertRaises(ValueError):
            agentless_discovery.NeighborSettings(reportMinutes=5)
        with self.assertRaises(ValueError):
            agentless_discovery.NeighborSettings(reportMinutes=24 * 60 + 1)
