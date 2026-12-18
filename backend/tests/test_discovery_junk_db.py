"""Neighbor rows stored before the junk filter existed are removed once at start, with counts per reason;
a second start removes nothing. TEST_DATABASE_URL must permit CREATE DATABASE."""
import os
import unittest
import uuid
from pathlib import Path

import asyncpg

import agentless_discovery
import discovery_status

ROWS = [  # (mac, ip, interface, kept)
    ("aabbcc000001", "10.0.0.5", "Ethernet", True),
    ("ffffffffffff", "10.0.0.255", "Ethernet", False),
    ("ffffffffffff", "10.0.0.7", "Ethernet", False),
    ("01005e0000fb", "224.0.0.251", "Ethernet", False),
    ("333300000016", "10.0.0.8", "Ethernet", False),
    ("0242ac110002", "172.17.0.2", "docker0", False),
    ("0242ac120003", "172.18.0.3", "br-0123456789ab", False),
    ("00155d000001", "172.20.0.5", "vEthernet (Default Switch)", False),
]


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class JunkCleanup(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "djunk_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (discovery_status, agentless_discovery):
            await module.ensure_schema(self.pool)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')

    async def test_cleanup_once_with_counts_then_nothing(self):
        async with self.pool.acquire() as conn:
            for mac, ip, interface, _ in ROWS:
                await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, mac, ip, details)
                                      VALUES ($1, 'neighbor', $2, $3, jsonb_build_object('interface', $4::text))""",
                                   f"neighbor:{mac}:{ip}", mac, ip, interface)
            # an AD row without a MAC is never touched
            await conn.execute("INSERT INTO discovery_hosts (identity_key, source, hostname) VALUES ('ad:x', 'ad', 'WKS-01')")
        removed = await agentless_discovery.cleanup_junk(self.pool)
        assert removed == {"multicast": 2, "broadcast": 1, "broadcast_mac": 1, "interface": 3}
        await discovery_status.flush(self.pool)  # the counters are written once a minute (R6-13), here at once
        async with self.pool.acquire() as conn:
            left = await conn.fetch("SELECT mac FROM discovery_hosts WHERE source = 'neighbor'")
            assert [r["mac"] for r in left] == [mac for mac, _, _, kept in ROWS if kept]
            assert await conn.fetchval("SELECT count(*) FROM discovery_hosts WHERE source = 'ad'") == 1
            counts = await conn.fetchval("SELECT counts FROM discovery_method_status WHERE method = 'neighbor'")
            assert '"cleaned_interface": 3' in counts
        assert await agentless_discovery.cleanup_junk(self.pool) == {}
