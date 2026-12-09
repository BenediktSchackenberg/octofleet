"""The agents' routes find their node with UPPER(hostname) = UPPER($1) OR UPPER(node_id) = UPPER($1) OR
id::text = $1. inventory.ensure_indexes builds an index for every branch, so PostgreSQL can answer it with
index scans instead of reading all nodes per agent request (tests/perf/README.md: at 10,000 nodes a seq scan
per long-poll was the largest DB cost of the load test)."""
import os
import unittest
import uuid
from pathlib import Path

import asyncpg

from routers import inventory

ROOT = Path(__file__).parents[2]
# the lookups of the agents' frequent requests (the job creation's LIMIT 1 lookup may stay a seq scan that
# stops at its first hit)
LOOKUPS = (
    # routers/agent_wait.py, main.py (jobs/pending)
    "SELECT id FROM nodes WHERE UPPER(hostname) = UPPER($1) OR UPPER(node_id) = UPPER($1) OR id::text = $1",
    # routers/remediation.py, the long-poll's work check
    "SELECT id FROM nodes WHERE UPPER(hostname) = UPPER($1) OR UPPER(node_id) = UPPER($1)",
    # main.py (live data)
    "SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1",
)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class NodeLookupUsesIndexes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "nodelookup_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name,
                                              min_size=1, max_size=2)
        async with self.pool.acquire() as conn:
            await conn.execute((ROOT / "backend/schema-full.sql").read_text())
            await conn.execute("""INSERT INTO nodes (node_id, hostname)
                                  SELECT 'agent-' || i, 'HOST-' || i FROM generate_series(1, 2000) i""")
            await conn.execute("ANALYZE nodes")

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def plans(self):
        async with self.pool.acquire() as conn:
            return {sql: "\n".join(r[0] for r in await conn.fetch("EXPLAIN " + sql.replace("$1", "'host-42'")))
                    for sql in LOOKUPS}

    async def test_lookups_use_indexes(self):
        before = await self.plans()
        self.assertTrue(any("Seq Scan on nodes" in p for p in before.values()))
        await inventory.ensure_indexes(self.pool)
        await inventory.ensure_indexes(self.pool)  # a second start keeps them
        for sql, plan in (await self.plans()).items():
            self.assertNotIn("Seq Scan on nodes", plan, sql)
        async with self.pool.acquire() as conn:
            found = await conn.fetch("SELECT id FROM nodes WHERE UPPER(hostname) = UPPER($1) OR UPPER(node_id) = UPPER($1) "
                                     "OR id::text = $1", "host-42")
            self.assertEqual(len(found), 1)
            names = {r[0] for r in await conn.fetch(
                "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE i.indisvalid")}
        self.assertTrue({name for name, _ in inventory.NODE_LOOKUP_INDEXES} <= names)


if __name__ == "__main__":
    unittest.main()
