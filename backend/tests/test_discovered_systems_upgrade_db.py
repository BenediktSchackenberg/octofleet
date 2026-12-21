"""The PXE registry from v0.8.1 (no first_seen/last_seen): the columns are added and the rows keep their own times
(created_at, updated_at), not the time of the upgrade; a second start changes nothing. TEST_DATABASE_URL must
permit CREATE DATABASE."""
import os
import unittest
import uuid

import asyncpg

import discovered_systems

# discovered_systems as v0.8.1's schema-full.sql created it
V0_8_1 = """
    CREATE TABLE discovered_systems (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), mac_address text UNIQUE, ip_address text, hostname text,
        manufacturer text, model text, serial_number text, bios_version text, cpu_info text, memory_mb integer,
        disk_info jsonb, boot_mode text, created_at timestamptz DEFAULT now(), updated_at timestamptz DEFAULT now());
    INSERT INTO discovered_systems (mac_address, hostname, created_at, updated_at) VALUES
        ('02:0A:00:00:00:01', 'pxe-01', '2025-11-11 08:00+00', '2025-11-12 08:00+00'),
        ('02:0A:00:00:00:02', 'pxe-02', '2026-12-01 08:00+00', NULL),
        ('02:0A:00:00:00:03', NULL, NULL, NULL);
"""


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class FromV081(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "pxe081_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=2)
        async with self.pool.acquire() as conn:
            await conn.execute(V0_8_1)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def times(self):
        async with self.pool.acquire() as conn:
            return {row["mac_address"]: (row["first_seen"].isoformat()[:16], row["last_seen"].isoformat()[:16])
                    for row in await conn.fetch("SELECT mac_address, first_seen, last_seen FROM discovered_systems")}

    async def test_the_rows_keep_their_times(self):
        await discovered_systems.ensure_schema(self.pool)
        times = await self.times()
        self.assertEqual(times["02:0A:00:00:00:01"], ("2025-11-11T08:00", "2025-11-12T08:00"))
        self.assertEqual(times["02:0A:00:00:00:02"], ("2026-12-01T08:00", "2026-12-01T08:00"))
        self.assertIn("02:0A:00:00:00:03", times)  # no times at all: the upgrade's time, as before

        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovered_systems SET last_seen = '2026-12-16 09:00+00' WHERE mac_address = '02:0A:00:00:00:01'")
        await discovered_systems.ensure_schema(self.pool)  # the next start: nothing is taken back
        self.assertEqual((await self.times())["02:0A:00:00:00:01"], ("2025-11-11T08:00", "2026-12-16T09:00"))
