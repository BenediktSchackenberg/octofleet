"""A user with entries in the audit log (a wrong password is enough) or who gave someone a role can be deleted, and the audit log still says who did what.

Uses real PostgreSQL transactions and the production HTTP authentication dependencies.
TEST_DATABASE_URL must point to a disposable database server with CREATEDB permission.
"""
import asyncio
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import asyncpg
import httpx

import account_deletion
import audit_query
import dependencies
import main
from auth import hash_password
from dependencies import get_db

# the constraints of installations up to v0.13.1: both refuse to delete the user
OLD_CONSTRAINTS = """
    ALTER TABLE audit_log DROP CONSTRAINT IF EXISTS audit_log_user_id_fkey;
    ALTER TABLE user_roles DROP CONSTRAINT IF EXISTS user_roles_assigned_by_fkey;
    ALTER TABLE audit_log ADD CONSTRAINT audit_log_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(id);
    ALTER TABLE user_roles ADD CONSTRAINT user_roles_assigned_by_fkey FOREIGN KEY (assigned_by) REFERENCES users(id);"""


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class DeleteUserTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.database = "delete_user_" + uuid4().hex
        cls.password = "Test-delete-user-9!"
        cls.password_hash = hash_password(cls.password)

        async def create():
            admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
            try:
                await admin.execute(f'CREATE DATABASE "{cls.database}"')
                conn = await asyncpg.connect(os.environ["TEST_DATABASE_URL"], database=cls.database)
                try:
                    await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text(encoding="utf-8"))
                finally:
                    await conn.close()
            finally:
                await admin.close()
        asyncio.run(create())

    @classmethod
    def tearDownClass(cls):
        async def drop():
            admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
            try:
                await admin.execute(f'DROP DATABASE "{cls.database}" WITH (FORCE)')
            finally:
                await admin.close()
        asyncio.run(drop())

    async def asyncSetUp(self):
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.database, min_size=1, max_size=3)
        await self.pool.execute("TRUNCATE users, roles, audit_log CASCADE")
        await self.pool.execute(OLD_CONSTRAINTS)  # every test runs on an upgraded installation
        await audit_query.ensure_schema(self.pool)
        await account_deletion.ensure_schema(self.pool)
        self.patches = [patch.object(main, "db_pool", self.pool), patch.object(dependencies, "db_pool", self.pool)]
        for item in self.patches:
            item.start()
        main.app.dependency_overrides[get_db] = lambda: self.pool
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, client=("127.0.0.1", 1)),
                                       base_url="http://test")
        self.admin = await self.user("chief", superuser=True)
        self.token = await self.login("chief")

    async def asyncTearDown(self):
        await self.client.aclose()
        main.app.dependency_overrides.clear()
        for item in reversed(self.patches):
            item.stop()
        await self.pool.close()

    async def user(self, name, superuser=False):
        return await self.pool.fetchval("INSERT INTO users(username, password_hash, is_superuser) VALUES($1, $2, $3) RETURNING id",
                                        name, self.password_hash, superuser)

    async def login(self, name):
        response = await self.client.post("/api/v1/auth/login", json={"username": name, "password": self.password})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["access_token"]

    async def wrong_password(self, name):
        """The simplest entry of a user: a refused sign-in"""
        response = await self.client.post("/api/v1/auth/login", json={"username": name, "password": "wrong"})
        self.assertEqual(response.status_code, 401, response.text)

    async def request(self, method, path, token=None, **kwargs):
        return await self.client.request(method, "/api/v1" + path,
                                         headers={"Authorization": "Bearer " + (token or self.token)}, **kwargs)

    async def audit(self, **params):
        response = await self.request("GET", "/audit", params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["entries"]

    async def delete(self, user_id, expected=200):
        response = await self.request("DELETE", f"/users/{user_id}")
        self.assertEqual(response.status_code, expected, response.text)

    async def test_a_user_with_entries_is_deleted_and_stays_named_in_the_audit_log(self):
        user_id = await self.user("Dana")
        await self.wrong_password("Dana")
        before = [(e["id"], e["timestamp"], e["action"], e["user_id"], e["username"], e["details"]) for e in await self.audit(user="dana")]
        self.assertEqual([b[4] for b in before], ["Dana"])
        await self.delete(user_id)
        self.assertIsNone(await self.pool.fetchval("SELECT 1 FROM users WHERE id = $1", user_id))
        for who in ("dana", str(user_id)):  # by name in any case, and by ID
            after = [(e["id"], e["timestamp"], e["action"], e["user_id"], e["username"], e["details"]) for e in await self.audit(user=who)]
            self.assertEqual(after, before)

    async def test_the_deletion_itself_is_recorded(self):
        user_id = await self.user("Dana")
        await self.request("POST", f"/users/{user_id}/password", json={"new_password": "Another-password-7!"})
        await self.delete(user_id)
        entries = await self.audit(resource_id=str(user_id))
        self.assertEqual([(e["action"], e["username"], e["resource_name"]) for e in entries],
                         [("user.deleted", "chief", "Dana"), ("user.password_reset", "chief", "Dana")])

    async def test_a_user_who_gave_roles_is_deleted_and_the_roles_stay(self):
        role = await self.pool.fetchval("INSERT INTO roles(name, permissions) VALUES('desk', '{jobs:read}') RETURNING id")
        giver, holder = await self.user("Dana"), await self.user("Kim")
        await self.pool.execute("INSERT INTO user_roles(user_id, role_id, assigned_by) VALUES($1, $2, $3)", holder, role, giver)
        await self.delete(giver)
        self.assertEqual(await self.pool.fetch("SELECT user_id, role_id, assigned_by FROM user_roles"), [(holder, role, None)])

    async def test_a_new_user_with_the_same_name_does_not_take_over_the_old_entries(self):
        old = await self.user("Dana")
        await self.wrong_password("Dana")
        await self.delete(old)
        new = await self.user("Dana")
        await self.wrong_password("Dana")
        self.assertEqual([e["user_id"] for e in await self.audit(user="Dana")], [str(new), str(old)])
        self.assertEqual(len(await self.audit(user=str(new))), 1)

    async def test_the_statistics_still_count_a_deleted_user(self):
        user_id = await self.user("Dana")
        for _ in range(3):
            await self.wrong_password("Dana")
        await self.delete(user_id)
        top = (await self.request("GET", "/audit-log/stats")).json()["top_users"]
        self.assertEqual({t["username"]: t["count"] for t in top}, {"Dana": 3, "chief": 1})

    async def test_nothing_is_recorded_when_the_deletion_is_refused(self):
        await self.delete(self.admin, 400)
        await self.delete(uuid4(), 404)
        role = await self.pool.fetchval("INSERT INTO roles(name, permissions) VALUES('people', '{users:write}') RETURNING id")
        helper = await self.user("Kim")
        await self.pool.execute("INSERT INTO user_roles(user_id, role_id) VALUES($1, $2)", helper, role)
        response = await self.request("DELETE", f"/users/{self.admin}", await self.login("Kim"))
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(await self.audit(action="user.deleted"), [])

    async def test_the_token_of_a_deleted_user_is_refused(self):
        user_id = await self.user("Dana")
        token = await self.login("Dana")
        await self.delete(user_id)
        self.assertEqual((await self.request("GET", "/auth/me", token)).status_code, 401)

    async def test_the_start_changes_the_constraints_once_and_a_new_database_has_them(self):
        sql = """SELECT conname, confdeltype::text FROM pg_constraint
                  WHERE conname IN ('audit_log_user_id_fkey', 'user_roles_assigned_by_fkey')"""
        self.assertEqual([tuple(r) for r in await self.pool.fetch(sql)], [("user_roles_assigned_by_fkey", "n")])
        oid = "SELECT oid FROM pg_constraint WHERE conname = 'user_roles_assigned_by_fkey'"
        first = await self.pool.fetchval(oid)
        await audit_query.ensure_schema(self.pool)
        await account_deletion.ensure_schema(self.pool)
        self.assertEqual(await self.pool.fetchval(oid), first)
        schema = (Path(__file__).parents[1] / "schema-full.sql").read_text(encoding="utf-8")
        self.assertNotIn("audit_log_user_id_fkey", schema)
        self.assertIn("REFERENCES public.users(id) ON DELETE SET NULL", schema)
