"""query_schema on a database of an older version: old entries without a known user are kept and shown to admins only,
the columns are added once, a deleted user's history goes with them, the retention removes old entries."""
import os
import unittest
import uuid
from pathlib import Path

import asyncpg

import query_schema
import retention
from auth import CurrentUser
from routers import query_engine as qe

NODES = '{"from": "nodes", "select": ["hostname"]}'


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class QuerySchema(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "queryschema_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=2)
        await self.pool.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        await retention.ensure_schema(self.pool)
        # the tables of the version before: without the accounts
        ddl, _ = query_schema.split(query_schema.MIGRATION.read_text())
        await self.pool.execute(ddl[:ddl.index("-- Who saved or ran it")])
        await self.pool.execute("INSERT INTO saved_queries (name, query_dsl, is_public) VALUES ('old public', $1, true), ('old private', $1, false)", NODES)
        await self.pool.execute("INSERT INTO query_history (query_dsl, created_at) VALUES ($1, now() - interval '91 days'), ($1, now())", NODES)
        await query_schema.ensure_schema(self.pool)
        self.users = {}
        for name, permissions in (("anna", ["query:execute"]), ("chief", ["*"])):
            user_id = await self.pool.fetchval("INSERT INTO users (username, password_hash) VALUES ($1, 'x') RETURNING id", name)
            self.users[name] = CurrentUser(str(user_id), name, permissions)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def saved(self, user):
        return sorted(q["name"] for q in await qe.list_saved_queries(None, None, None, None, None, 0, self.users[user], self.pool))

    async def history(self, user):
        return (await qe.list_query_history(None, None, None, None, 50, 0, self.users[user], self.pool))["total"]

    async def test_old_entries_are_kept_and_shown_to_admins(self):
        self.assertEqual(await self.saved("anna"), ["old public"])
        self.assertEqual(await self.saved("chief"), ["old private", "old public"])
        self.assertEqual((await self.history("anna"), await self.history("chief")), (0, 2))

    async def test_a_second_start_changes_nothing(self):
        count = "SELECT count(*) FROM pg_constraint WHERE contype = 'f' AND confrelid = 'users'::regclass AND conrelid IN ('saved_queries'::regclass, 'query_history'::regclass)"
        self.assertEqual(await self.pool.fetchval(count), 2)
        await query_schema.ensure_schema(self.pool)
        self.assertEqual(await self.pool.fetchval(count), 2)
        self.assertEqual(await self.pool.fetchval("SELECT count(*) FROM saved_queries"), 2)

    async def test_the_version_before_still_writes(self):
        await self.pool.execute("INSERT INTO saved_queries (name, query_dsl) VALUES ('from before', $1)", NODES)
        await self.pool.execute("INSERT INTO query_history (query_dsl) VALUES ($1)", NODES)
        self.assertEqual(await self.history("chief"), 3)

    async def test_a_deleted_user_takes_the_history_along(self):
        anna = self.users["anna"]
        await qe.execute_query(qe.ExecuteQueryRequest(**{"from": "nodes"}), anna, self.pool)
        for public in (True, False):
            await qe.create_saved_query(qe.SavedQueryCreate(name=f"anna {public}", query_dsl={"from": "nodes"}, is_public=public), anna, self.pool)
        self.assertEqual(await self.history("anna"), 1)
        await self.pool.execute("DELETE FROM users WHERE username = 'anna'")
        self.assertEqual(await self.pool.fetchval("SELECT count(*) FROM query_history WHERE run_by = 'anna'"), 0)
        self.assertEqual(await self.saved("chief"), ["anna False", "anna True", "old private", "old public"])

    async def test_retention_removes_old_entries_once_activated(self):
        target = retention.TARGETS["query_history"]
        await self.pool.execute("UPDATE retention_config SET management_enabled = false WHERE category = 'query_history'")
        self.assertIsNone(await retention.purge_rows(self.pool, target))
        await self.pool.execute("UPDATE retention_config SET management_enabled = true WHERE category = 'query_history'")
        self.assertEqual(await retention.purge_rows(self.pool, target), 1)
        self.assertEqual(await self.history("chief"), 1)
