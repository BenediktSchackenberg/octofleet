"""Retention for discovery (Settings -> Retention): devices and PXE systems not seen for the period, finished agent
installations and probe runs are deleted in batches through their time index; what is still in use stays (a
running install, a probe in progress, a PXE system being provisioned). TEST_DATABASE_URL must permit CREATE DATABASE."""
import os
import unittest
import uuid
from pathlib import Path

import asyncpg

import agentless_discovery
import client_push
import discovered_systems
import discovery_status
import push_keys
import retention


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class DiscoveryRetention(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "dret_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (discovery_status, agentless_discovery, client_push, push_keys, discovered_systems, retention):
            await module.ensure_schema(self.pool)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def host(self, conn, days_ago: int) -> uuid.UUID:
        return await conn.fetchval("""INSERT INTO discovery_hosts (identity_key, source, ip, last_seen)
                                      VALUES ($1, 'probe', '10.60.0.1', now() - make_interval(days => $2)) RETURNING id""",
                                   f"probe:{uuid.uuid4()}", days_ago)

    async def test_old_rows_go_rows_in_use_stay(self):
        async with self.pool.acquire() as conn:
            # a new installation: the categories are managed at once
            managed = {row["category"]: row["management_enabled"] for row in await conn.fetch("SELECT category, management_enabled FROM retention_config")}
            self.assertTrue(all(managed[c] for c in ("discovered_devices", "pxe_systems", "agent_installations", "discovery_probe_runs")))
            old, fresh, installing = await self.host(conn, 200), await self.host(conn, 10), await self.host(conn, 10)
            jobs = {}
            # every finished state goes after the period (also cancelled), no open one does
            for name, host, status, days in (("done", installing, "succeeded", 400), ("running", installing, "running", 400),
                                             ("recent", installing, "failed", 30), ("cancelled", installing, "cancelled", 400),
                                             ("stopped", installing, "failed", 401), ("waiting", installing, "awaiting_host_key", 400),
                                             ("retry", installing, "retry", 400), ("queued", installing, "queued", 400),
                                             ("agent", installing, "waiting_for_agent", 400)):
                jobs[name] = await conn.fetchval("""INSERT INTO client_push_jobs (host_id, transport, server_url, status, updated_at)
                                                    VALUES ($1, 'ssh', 'https://octofleet.example.com', $2,
                                                            now() - make_interval(days => $3)) RETURNING id""", host, status, days)
            probes = {}
            for status in ("completed", "running"):
                probes[status] = await conn.fetchval("""INSERT INTO discovery_probe_jobs (cidr, status, created_at)
                                                        VALUES ('10.61.0.0/24', $1, now() - interval '400 days') RETURNING id""", status)
            for mac, status in (("02:00:00:00:00:01", "discovered"), ("02:00:00:00:00:02", "provisioning")):
                await conn.execute("""INSERT INTO discovered_systems (mac_address, status, last_seen)
                                      VALUES ($1, $2, now() - interval '200 days')""", mac, status)

        for category in ("discovered_devices", "pxe_systems", "agent_installations", "discovery_probe_runs"):
            self.assertIsNotNone(await retention.purge_rows(self.pool, retention.TARGETS[category], batch=1, sleep=_no_wait), category)

        async with self.pool.acquire() as conn:
            self.assertEqual({r["id"] for r in await conn.fetch("SELECT id FROM discovery_hosts")}, {fresh, installing})
            self.assertEqual({r["id"] for r in await conn.fetch("SELECT id FROM client_push_jobs")},
                             {jobs[n] for n in ("running", "recent", "waiting", "retry", "queued", "agent")})
            self.assertEqual({r["id"] for r in await conn.fetch("SELECT id FROM discovery_probe_jobs")}, {probes["running"]})
            self.assertEqual([r["status"] for r in await conn.fetch("SELECT status FROM discovered_systems")], ["provisioning"])
            deleted = {r["category"]: r["last_purge_deleted"] for r in await conn.fetch("SELECT category, last_purge_deleted FROM retention_config")}
        self.assertEqual((deleted["discovered_devices"], deleted["agent_installations"], deleted["discovery_probe_runs"], deleted["pxe_systems"]),
                         (1, 3, 1, 1))



@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class RetentionBeforeDiscoveryTables(unittest.IsolatedAsyncioTestCase):
    """Retention starts without the tables the discovery modules create at startup (schema-full.sql only):
    the status lists them without size or index, and their purge waits instead of failing."""
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "dret0_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
            await conn.execute("DROP TABLE IF EXISTS discovery_hosts, discovery_probe_jobs CASCADE")
        await retention.ensure_schema(self.pool)
        await retention.apply_on_startup(self.pool)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def test_status_and_purge_without_the_tables(self):
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE retention_config SET management_enabled = true")
            items = {i["category"]: i for i in await retention.status(conn)}
        for category in ("discovered_devices", "discovery_probe_runs"):
            self.assertEqual((items[category]["size_bytes"], items[category]["oldest"], items[category]["index_ready"]),
                             (None, None, False), category)
            self.assertIsNone(await retention.purge_rows(self.pool, retention.TARGETS[category], sleep=_no_wait), category)


async def _no_wait(_seconds):
    return None
