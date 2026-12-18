"""R6-13: neighbor report and PXE counters on a real database: nothing is written per report - flush() writes once
per method, and keeps the counts when it fails. TEST_DATABASE_URL must permit CREATE DATABASE."""
import json
import os
import unittest
import uuid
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
