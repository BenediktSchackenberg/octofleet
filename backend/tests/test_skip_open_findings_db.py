"""A skipped Auto-Fix job counts its findings that still apply - its CVEs on a version the node still has installed -
for the "fix source behind" alert (routers/remediation._SKIP_SQL). It counted node_vulnerabilities, a table the
scanner does not fill, so the count was always 0 and the alert never fired (test server, 2026-12-14)."""
import asyncio
import json
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock

import asyncpg

import node_removal
import remediation
import vulnerability
import vulnerability_cache
from routers import remediation as router


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class SkipOpenFindings(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "skipopen_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=2)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        await node_removal.ensure_schema_on(self.pool)
        self.refresh = mock.patch.object(vulnerability_cache, "request_fleet_refresh")
        self.refresh.start()
        await vulnerability.ensure_schema(self.pool)
        await remediation.ensure_schema(self.pool)

    async def asyncTearDown(self):
        self.refresh.stop()
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def seed(self, conn):
        # software_current.on_windows follows the node's OS name (a trigger)
        node = await conn.fetchval("""INSERT INTO nodes (node_id, hostname, os_name)
                                      VALUES ('pc-1', 'pc-1', 'Microsoft Windows 11 Pro') RETURNING id""")
        await conn.execute("INSERT INTO software_current (node_id, name, version) VALUES ($1, 'Example Browser', '158.0.1')",
                           node)
        ids = [await conn.fetchval("""INSERT INTO vulnerabilities (software_name, software_version, cve_id, severity,
                                          match_source, fixed_version)
                                      VALUES ('Example Browser', '158.0.1', $1, 'HIGH', 'nvd_cpe', '159.0.2') RETURNING id""",
                                   cve) for cve in ("CVE-2026-0001", "CVE-2026-0002")]
        jobs = [await conn.fetchval("""INSERT INTO remediation_jobs (node_id, software_name, software_version, cve_id,
                                           status, vulnerability_id, vulnerability_ids)
                                       VALUES ($1, 'Example Browser', '158.0.1', 'CVE-2026-0001', 'skipped', $2, $3)
                                       RETURNING id""", node, ids[0], ids) for _ in range(3)]
        return node, jobs[-1]

    async def history(self, conn, node, installed, status="sent"):
        await conn.execute("""INSERT INTO alert_history (event_type, event_data, status)
                              VALUES ('remediation_fix_source_behind', $1::jsonb, $2)""",
                           json.dumps({"node_id": str(node), "software": "Example Browser", "installed": installed}), status)

    async def test_open_findings_of_a_skipped_job(self):
        async with self.pool.acquire() as conn:
            node, job = await self.seed(conn)
            row = await conn.fetchrow(router._SKIP_SQL, job)
            self.assertEqual((row["skip_count"], row["open_findings"], row["hostname"], row["alerted"]),
                             (3, 2, "pc-1", False))
            self.assertEqual(sorted(row["fixed"]), ["159.0.2", "159.0.2"])
            # sent once per node and installed version: another version or a failed send does not count, this one does
            for installed, status in (("157.0.1", "sent"), ("158.0.1", "failed"), ("158.0.1", "sent")):
                await self.history(conn, node, installed, status)
                row = await conn.fetchrow(router._SKIP_SQL, job)
                self.assertEqual(row["alerted"], (installed, status) == ("158.0.1", "sent"))
            # the browser updated itself meanwhile: nothing stays open, no alert
            await conn.execute("UPDATE software_current SET version = '159.0.2' WHERE node_id = $1", node)
            row = await conn.fetchrow(router._SKIP_SQL, job)
            self.assertEqual(row["open_findings"], 0)


    async def test_the_alert_is_sent_once_from_the_third_skip_on(self):
        async with self.pool.acquire() as conn:
            node, job = await self.seed(conn)
        trigger = mock.AsyncMock()
        with mock.patch.object(router, "get_pool", return_value=self.pool), \
                mock.patch.object(router.alert_notify, "trigger_alert", trigger):
            await router._record_skip(job, "no_newer", "No available upgrade found.")
            await asyncio.gather(*router._alert_tasks)
            trigger.assert_awaited_once()
            event_type, data = trigger.await_args.args[1:]
            self.assertEqual(event_type, "remediation_fix_source_behind")
            self.assertEqual((data["node_id"], data["software"], data["installed"], data["open_findings"]),
                             (str(node), "Example Browser", "158.0.1", 2))
            self.assertIn("the CVEs need 159.0.2", data["message"])
            # the rule's channel got it: the fourth skip does not send it again
            async with self.pool.acquire() as conn:
                await self.history(conn, node, "158.0.1")
                job4 = await conn.fetchval("""INSERT INTO remediation_jobs (node_id, software_name, software_version, cve_id,
                                                  status, vulnerability_id, vulnerability_ids)
                                              SELECT node_id, software_name, software_version, cve_id, 'skipped',
                                                     vulnerability_id, vulnerability_ids
                                                FROM remediation_jobs WHERE id = $1 RETURNING id""", job)
            trigger.reset_mock()
            await router._record_skip(job4, "no_newer", "No available upgrade found.")
            await asyncio.gather(*router._alert_tasks)
            trigger.assert_not_awaited()
            async with self.pool.acquire() as conn:
                self.assertEqual(await conn.fetchval("SELECT skip_reason FROM remediation_jobs WHERE id = $1", job4),
                                 "no_newer")

if __name__ == "__main__":
    unittest.main()
