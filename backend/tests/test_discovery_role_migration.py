"""Discovery's own permissions on an upgrade: each custom role gets the discovery permission matching what it had
(settings:read or nodes:read: discovery:read; settings:write: discovery:manage; nodes:push: discovery:push), once -
a permission an admin takes away afterwards stays away. TEST_DATABASE_URL must permit CREATE DATABASE."""
import os
import unittest
import uuid
from pathlib import Path

import asyncpg

import agentless_discovery


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class RoleMigration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "roles_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.conn = await asyncpg.connect(os.environ["TEST_DATABASE_URL"], database=self.name)
        await self.conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())

    async def asyncTearDown(self):
        await self.conn.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def role(self, name, permissions):
        await self.conn.execute("INSERT INTO roles (name, permissions, is_system) VALUES ($1, $2, false)", name, permissions)

    async def permissions(self, name):
        return set(await self.conn.fetchval("SELECT permissions FROM roles WHERE name = $1", name))

    async def test_each_role_keeps_what_it_could_do_once(self):
        await self.role("helpdesk", ["nodes:read"])
        await self.role("settings-admins", ["settings:read", "settings:write"])
        await self.role("installers", ["nodes:read", "nodes:push"])
        await self.role("node-editors", ["nodes:write"])
        await self.role("wildcard", ["settings:*"])
        await self.role("unrelated", ["packages:read"])
        await self.role("builtin-like", [])
        await agentless_discovery.migrate_role_permissions(self.conn)
        self.assertEqual(await self.permissions("helpdesk"), {"nodes:read", "discovery:read"})
        self.assertEqual(await self.permissions("settings-admins"),
                         {"settings:read", "settings:write", "discovery:read", "discovery:manage"})
        self.assertEqual(await self.permissions("installers"), {"nodes:read", "nodes:push", "discovery:read", "discovery:push"})
        self.assertEqual(await self.permissions("node-editors"), {"nodes:write"})  # ignore: not carried over (see docs)
        self.assertEqual(await self.permissions("wildcard"), {"settings:*", "discovery:read", "discovery:manage"})
        self.assertEqual(await self.permissions("unrelated"), {"packages:read"})
        self.assertEqual(await self.permissions("builtin-like"), set())

        # an admin takes discovery:read away from the helpdesk; the next start does not give it back
        await self.conn.execute("UPDATE roles SET permissions = '{nodes:read}' WHERE name = 'helpdesk'")
        await agentless_discovery.migrate_role_permissions(self.conn)
        self.assertEqual(await self.permissions("helpdesk"), {"nodes:read"})
