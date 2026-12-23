"""Deleting a group cleans up what only exists for it (app/db/group_usage.py) - on the real schema
(schema-full.sql plus the modules' own tables): every use is listed before, the rows are gone after, and
another group's rows stay."""
import os
import unittest
import uuid
from pathlib import Path

import asyncpg

import device_notifications
from app.db import group_tree, group_usage

ROOT = Path(__file__).parents[2]


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class GroupDeleteCleansUp(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "groupusage_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name,
                                              min_size=1, max_size=2)
        async with self.pool.acquire() as conn:
            await conn.execute((ROOT / "backend/schema-full.sql").read_text())
        await group_tree.ensure_schema(self.pool)
        await group_usage.ensure_schema(self.pool)
        await device_notifications.ensure_schema(self.pool)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def test_device_notification_settings_go_with_the_group(self):
        async with self.pool.acquire() as conn:
            gone, kept = [await conn.fetchval("INSERT INTO groups (name) VALUES ($1) RETURNING id", n) for n in ("Gone", "Kept")]
            for gid in (gone, kept):
                await device_notifications.set_settings(conn, "group", str(gid), {"enabled": True}, "admin")
            await device_notifications.set_settings(conn, "all", None, {"enabled": False}, "admin")

            uses = await group_usage.usage(conn, gone)
            assert {"kind": "notification_settings", "count": 1, "names": [], "effect": "deleted"} in uses, uses

            async with conn.transaction():
                await group_usage.clean_up(conn, gone)
                await conn.execute("DELETE FROM groups WHERE id = $1", gone)
            rows = await conn.fetch("SELECT target_type, target_id FROM notification_settings ORDER BY target_type")
            assert [(r["target_type"], r["target_id"]) for r in rows] == [("all", None), ("group", kept)]
            assert not any(u["kind"] == "notification_settings" for u in await group_usage.usage(conn, gone))

    async def test_enrollment_tokens_lose_the_group(self):
        """enrollment_tokens.target_group_id has no foreign key in a fresh schema: the token is listed and cleared, a
        registration not yet placed in the group loses it too, one already placed keeps its record"""
        async with self.pool.acquire() as conn:
            gone, kept = [await conn.fetchval("INSERT INTO groups (name) VALUES ($1) RETURNING id", n) for n in ("Gone", "Kept")]
            token = await conn.fetchval("INSERT INTO enrollment_tokens (token, name, target_group_id) VALUES ('t1', 'Branch', $1)"
                                        " RETURNING id", gone)
            other = await conn.fetchval("INSERT INTO enrollment_tokens (token, name, target_group_id) VALUES ('t2', 'HQ', $1)"
                                        " RETURNING id", kept)
            waiting = await conn.fetchval("INSERT INTO pending_nodes (hostname, target_group_id) VALUES ('SRV-01', $1)"
                                          " RETURNING id", gone)
            placed = await conn.fetchval("INSERT INTO pending_nodes (hostname, target_group_id, group_assigned_at)"
                                         " VALUES ('SRV-02', $1, now()) RETURNING id", gone)

            uses = await group_usage.usage(conn, gone)
            assert {"kind": "enrollment_tokens", "count": 1, "names": [], "effect": "cleared"} in uses, uses

            async with conn.transaction():
                await group_usage.clean_up(conn, gone)
                await conn.execute("DELETE FROM groups WHERE id = $1", gone)
            groups = dict(await conn.fetch("SELECT id, target_group_id FROM enrollment_tokens"))
            assert groups == {token: None, other: kept}
            pending = dict(await conn.fetch("SELECT id, target_group_id FROM pending_nodes"))
            assert pending == {waiting: None, placed: gone}
