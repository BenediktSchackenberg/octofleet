"""The worker of the approval rules and an inventory push of the same node (needs TEST_DATABASE_URL). They took the node's row and its
mark "to evaluate" in opposite orders: Postgres ended one of them ("deadlock detected"), and the push's package updates were not stored"""
import asyncio
import json
import os
import unittest
import uuid
from pathlib import Path

import asyncpg

import linux_rules
import linux_updates
from app.db import group_tree

UPDATES = {"packageManager": "apt", "release": {"id": "ubuntu", "versionId": "24.04"},
           "updates": [{"name": "openssl", "newVersion": "3.5.1-1", "arch": "amd64", "repository": "ci-updates"}]}


@unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "TEST_DATABASE_URL not set")
class WorkerAndPush(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "linux_rules_lock_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=2, max_size=4)
        self.node = uuid.uuid4()
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        await group_tree.ensure_schema(self.pool)  # the rules' triggers call it
        async with self.pool.acquire() as conn:
            await linux_updates.ensure_schema(conn)
            await linux_rules.ensure_schema(conn)
            await conn.execute("DELETE FROM linux_approval_dirty")
            await conn.execute("INSERT INTO nodes (id, node_id, hostname) VALUES ($1, $2, $2)", self.node, f"lock-{self.node.hex[:8]}")
            await conn.execute("INSERT INTO linux_data_current (node_id, updates) VALUES ($1, $2::jsonb)", str(self.node), json.dumps(UPDATES))
            await conn.execute(linux_rules.MARK_DIRTY, str(self.node))

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def test_neither_ends_the_other(self):
        async with self.pool.acquire() as push, self.pool.acquire() as worker:
            work = push.transaction()
            await work.start()
            await push.execute("UPDATE linux_data_current SET updated_at = now() WHERE node_id = $1", str(self.node))  # as a push begins
            taken = asyncio.create_task(linux_rules.process_dirty(worker))
            await asyncio.sleep(0.5)
            results = await asyncio.gather(linux_updates.store_node_updates(push, str(self.node), UPDATES), taken, return_exceptions=True)
            self.assertEqual([r for r in results if isinstance(r, asyncpg.PostgresError)], [])
            await work.commit()
            self.assertEqual(results, ["stored", 0])  # the node stays marked while its push runs
            self.assertEqual(await linux_rules.process_dirty(worker), 1)
            self.assertIsNotNone(await worker.fetchval("SELECT approval_evaluated_at FROM linux_data_current WHERE node_id = $1", str(self.node)))
            self.assertEqual(await worker.fetchval("SELECT count(*) FROM linux_approval_dirty"), 0)

    async def test_a_mark_without_linux_data_goes(self):
        async with self.pool.acquire() as conn:
            await conn.execute(linux_rules.MARK_DIRTY, str(uuid.uuid4()))
            self.assertEqual(await linux_rules.process_dirty(conn), 2)
            self.assertEqual(await linux_rules.process_dirty(conn), 0)
