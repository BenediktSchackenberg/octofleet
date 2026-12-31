"""The auditor role can be given to a user on a new and on an upgraded installation. TEST_DATABASE_URL must permit CREATE DATABASE."""
import os
import unittest
import uuid
from pathlib import Path

import asyncpg

import builtin_roles


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class AuditorRole(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "auditor_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.conn = await asyncpg.connect(os.environ["TEST_DATABASE_URL"], database=self.name)
        await self.conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())

    async def asyncTearDown(self):
        await self.conn.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def permissions(self):
        """None: no such role; []: the built-in permissions apply"""
        row = await self.conn.fetchrow("SELECT permissions FROM roles WHERE name = 'auditor'")
        return row and list(row["permissions"] or [])

    async def test_the_role_is_added_once(self):
        self.assertIsNone(await self.permissions())
        await builtin_roles.add_auditor(self.conn)
        self.assertEqual(await self.permissions(), [])
        await self.conn.execute("DELETE FROM roles WHERE name = 'auditor'")
        await builtin_roles.add_auditor(self.conn)
        self.assertIsNone(await self.permissions())

    async def test_an_own_role_of_that_name_keeps_its_permissions(self):
        await self.conn.execute("INSERT INTO roles (name, permissions, is_system) VALUES ('auditor', '{eventlog:read}', false)")
        await builtin_roles.add_auditor(self.conn)
        self.assertEqual(await self.permissions(), ["eventlog:read"])
