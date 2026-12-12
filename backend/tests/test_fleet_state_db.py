"""GET /patches/fleet at 10,000 nodes builds the whole row (_fleet_rows) for the page only and filters,
sorts and counts light rows (_fleet_state, one statement). The light rows must carry the same values as the
whole rows for every node - on the load fixture (tests/perf/fleet_updates_seed.sql) plus edge cases: an
update without KB ID or reboot estimate, a Defender signature update only, a Linux node whose list was
stored before the summary existed, a node that is neither Windows nor Linux, a removed node."""
import os
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

import asyncpg

import cluster_window
import device_notifications
import job_failures
import job_types
import msrc
from app.db import group_tree, group_usage
from routers import inventory, patches

ROOT = Path(__file__).parents[2]
FIELDS = ("id", "hostname", "os_family", "online", "pending", "security", "reboot")


def seed_sql(nodes: int) -> str:
    # psql meta-commands of the fixture, resolved for asyncpg
    sql = (ROOT / "tests/perf/fleet_updates_seed.sql").read_text()
    lines = [line for line in sql.splitlines() if not line.startswith("\\") and not line.startswith("  \\")]
    return "\n".join(lines).replace(":nodes", str(nodes))


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class FleetStateMatchesRows(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "fleetstate_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name,
                                              min_size=1, max_size=2)
        async with self.pool.acquire() as conn:
            await conn.execute((ROOT / "backend/schema-full.sql").read_text())
        await job_types.ensure_schema(self.pool)
        await job_failures.ensure_schema(self.pool)
        await group_usage.ensure_schema(self.pool)
        await group_tree.ensure_schema(self.pool)
        await patches.ensure_schema(self.pool)
        await inventory.ensure_schema(self.pool)
        await cluster_window.ensure_schema(self.pool)  # waiting_reason: a cluster node's installation in the rows
        await device_notifications.ensure_schema(self.pool)  # node_restart_state: the fleet rows read it
        async with self.pool.acquire() as conn:
            await msrc.ensure_schema(conn)  # msrc_windows_products: "behind Microsoft" in the fleet rows

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def edge_cases(self, conn):
        async def node(hostname, os_name, removal=None):
            return await conn.fetchval("""INSERT INTO nodes (node_id, hostname, os_name, removal_state)
                                          VALUES ($1, $1, $2, $3) RETURNING id""", hostname, os_name, removal)
        only_defender = await node("edge-defender", "Microsoft Windows 11 Pro")
        await conn.execute("""INSERT INTO node_available_updates (node_id, kb_id, title, category, reboot_behavior)
                              VALUES ($1, 'KB2267602', 'Security Intelligence Update', 'definition', 'never')""", only_defender)
        no_kb = await node("edge-no-kb", "Microsoft Windows Server 2022 Standard")
        await conn.execute("""INSERT INTO node_available_updates (node_id, kb_id, software_name, title, severity, category, reboot_behavior)
                              VALUES ($1, NULL, 'Driver', 'Intel - Display', NULL, NULL, NULL),
                                     ($1, 'KB5040010', NULL, 'Update', 'Important', 'Update', 'never')""", no_kb)
        legacy = await node("edge-legacy-linux", "Ubuntu 22.04.5 LTS")
        await conn.execute("""INSERT INTO linux_data_current (node_id, updates) VALUES ($1, $2::jsonb)""", str(legacy),
                           '{"totalUpdates": 3, "securityUpdates": 1, "updates": [{"name": "linux-image-6.8.0-1-generic"},'
                           ' {"name": "vim", "phased": true}, {"name": "curl"}]}')
        await node("edge-mac", "macOS 15.1")
        await node("edge-removed", "Microsoft Windows 11 Pro", removal="removed")
        await conn.execute("INSERT INTO node_patch_scans (node_id, status, reboot_pending) VALUES ($1, 'succeeded', true)", no_kb)

    async def test_light_rows_equal_the_whole_rows(self):
        async with self.pool.acquire() as conn:
            await conn.execute(seed_sql(400))
            await self.edge_cases(conn)
            light = await patches._fleet_state(conn)
            full = await patches._fleet_rows(conn)
        self.assertEqual(len(light), len(full))
        whole = {r["id"]: r for r in full}
        for row in light:
            expected = whole[row["id"]]
            self.assertEqual({k: row[k] for k in FIELDS}, {k: expected[k] for k in FIELDS}, row["hostname"])
            self.assertEqual(row["last_search"]["at"], expected["last_search"]["at"])
            self.assertEqual(row["last_search"]["status"], expected["last_search"]["status"])
        names = {r["hostname"] for r in light}
        self.assertNotIn("edge-mac", names)
        self.assertNotIn("edge-removed", names)
        by_name = {r["hostname"]: r for r in light}
        self.assertEqual(by_name["edge-defender"]["pending"], 0)
        self.assertEqual((by_name["edge-no-kb"]["pending"], by_name["edge-no-kb"]["security"]), (2, 1))
        self.assertEqual(by_name["edge-no-kb"]["reboot"], "pending")
        self.assertEqual((by_name["edge-legacy-linux"]["pending"], by_name["edge-legacy-linux"]["reboot"]), (2, "needed"))

        # the counts and every page, as the list computed them from the whole rows before
        now = datetime.now(timezone.utc)
        self.assertEqual(patches._fleet_counts(light, now), patches._fleet_counts(full, now))
        for query in ({}, {"sort": "hostname", "dir": "desc"}, {"sort": "reboot"}, {"sort": "last_search", "dir": "asc"},
                      {"sort": "os"}, {"os": "windows", "security": True}, {"reboot": True}, {"failed": True},
                      {"stale_days": 7}, {"offline": True}, {"q": "PERF-0001"}, {"pending": True, "os": "linux"}):
            for limit, offset in ((100, 0), (500, 0), (50, 350), (100, 10000)):
                a = patches._fleet_page(light, **query, limit=limit, offset=offset)
                b = patches._fleet_page(full, **query, limit=limit, offset=offset)
                self.assertEqual([r["id"] for r in a[0]], [r["id"] for r in b[0]], (query, limit, offset))
                self.assertEqual(a[1:], b[1:], query)

    async def test_page_rows_only(self):
        async with self.pool.acquire() as conn:
            await conn.execute(seed_sql(50))
            ids = [str(i) for i in await conn.fetchval("SELECT array_agg(id ORDER BY hostname) FROM nodes")][:3]
            rows = await patches._fleet_rows(conn, ids)
            self.assertEqual(sorted(r["id"] for r in rows), sorted(ids))
            self.assertEqual(await patches._fleet_rows(conn, []), [])


if __name__ == "__main__":
    unittest.main()
