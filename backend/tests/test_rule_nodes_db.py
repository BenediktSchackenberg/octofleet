"""The rule editor's maintenance window check (GET /remediation/rules/window-check) counts the nodes a rule matches
now from the findings Auto-Fix makes jobs of - installed software x NVD CPE findings - not from node_vulnerabilities,
which the scanner does not fill (the check never warned on the test server, 2026-12-14)."""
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

ALL = ["CRITICAL", "HIGH", "MEDIUM", "LOW"]


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class RuleNodes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "rulenodes_" + uuid.uuid4().hex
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

    async def node(self, conn, hostname, software=(), os_name="Microsoft Windows 11 Pro"):
        # software_current.on_windows follows the node's OS name (a trigger)
        node_id = await conn.fetchval("INSERT INTO nodes (node_id, hostname, os_name) VALUES ($1, $1, $2) RETURNING id",
                                      hostname, os_name)
        for name, version in software:
            await conn.execute("INSERT INTO software_current (node_id, name, version) VALUES ($1, $2, $3)",
                               node_id, name, version)
        return node_id

    async def finding(self, conn, name, version, cve, severity, source="nvd_cpe", **extra):
        cols = ["software_name", "software_version", "cve_id", "severity", "match_source", *extra]
        args = [name, version, cve, severity, source, *extra.values()]
        marks = ", ".join(f"${i}" for i in range(1, len(args) + 1))
        await conn.execute(f"INSERT INTO vulnerabilities ({', '.join(cols)}) VALUES ({marks})", *args)

    async def hosts(self, conn, severities, pattern):
        return sorted(r["hostname"] for r in await remediation.rule_nodes(conn, severities, pattern))

    async def test_nodes_with_a_matching_finding(self):
        async with self.pool.acquire() as conn:
            await self.node(conn, "pc-1", [("Example Browser", "158.0.1"), ("Example Zip", "1.0")])
            await self.node(conn, "pc-2", [("Example Browser", "158.0.1")])
            await self.node(conn, "pc-3", [("Example Browser", "159.0.1")])  # newer, no finding
            await self.node(conn, "pc-4", [("Example Zip", "1.0")])
            await self.finding(conn, "Example Browser", "158.0.1", "CVE-2026-0001", "HIGH")
            await self.finding(conn, "Example Zip", "1.0", "CVE-2026-0002", "LOW")
            # not a job's finding: matched only upstream, fixed only in another line
            await self.finding(conn, "Example Zip", "1.0", "CVE-2026-0003", "CRITICAL", source="nvd_upstream")
            await self.finding(conn, "Example Zip", "1.0", "CVE-2026-0004", "CRITICAL", fixed_other_line='{"line": "2"}')
            self.assertEqual(await self.hosts(conn, ALL, "^example browser$"), ["pc-1", "pc-2"])
            self.assertEqual(await self.hosts(conn, ALL, None), ["pc-1", "pc-2", "pc-4"])
            self.assertEqual(await self.hosts(conn, ["CRITICAL", "HIGH"], None), ["pc-1", "pc-2"])
            self.assertEqual(await self.hosts(conn, ["CRITICAL"], None), [])
            self.assertEqual(await self.hosts(conn, ALL, "^No Such App$"), [])
            with self.assertRaises(asyncpg.InvalidRegularExpressionError):
                await remediation.rule_nodes(conn, ALL, "(")

    async def test_software_also_on_a_non_windows_node_is_no_job_finding(self):
        async with self.pool.acquire() as conn:
            await self.node(conn, "pc-1", [("Example Lib", "2.0")])
            await self.node(conn, "linux-1", [("Example Lib", "2.0")], os_name="Ubuntu 24.04.1 LTS")
            await self.finding(conn, "Example Lib", "2.0", "CVE-2026-0005", "HIGH")
            self.assertEqual(await self.hosts(conn, ALL, None), [])


if __name__ == "__main__":
    unittest.main()
