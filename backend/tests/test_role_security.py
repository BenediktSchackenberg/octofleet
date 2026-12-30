"""Role edits cannot increase the caller's authority; role changes revoke old JWTs.

Uses real PostgreSQL transactions and the production HTTP authentication dependencies.
TEST_DATABASE_URL must point to a disposable database server with CREATEDB permission.
"""
import asyncio
import os
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import asyncpg
import httpx

import dependencies
import main
from auth import CurrentUser, hash_api_key, hash_password
from dependencies import _active_access_token, get_db
from routers import rbac
from routers.auth import get_my_permissions


class AgentPermissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_agent_permission_response_matches_authorization(self):
        permissions = dependencies._permissions_for_scopes(["agent"])
        result = await get_my_permissions(CurrentUser("system", "agent", permissions), None)
        self.assertEqual(set(result["permissions"]), set(permissions))
        self.assertNotIn("admin", result["roles"])


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class RoleSecurityTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.database = "role_security_" + uuid4().hex

        async def create():
            admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
            try:
                await admin.execute(f'CREATE DATABASE "{cls.database}"')
                conn = await asyncpg.connect(os.environ["TEST_DATABASE_URL"], database=cls.database)
                try:
                    await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text(encoding="utf-8"))
                except BaseException:
                    await conn.close()
                    await admin.execute(f'DROP DATABASE "{cls.database}" WITH (FORCE)')
                    raise
                finally:
                    await conn.close()
            finally:
                await admin.close()
        asyncio.run(create())
        cls.password = "Test-role-security-9!"
        cls.password_hash = hash_password(cls.password)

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
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.database,
                                              min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute("TRUNCATE users, roles CASCADE")
        self.patches = [patch.object(main, "db_pool", self.pool), patch.object(dependencies, "db_pool", self.pool)]
        for item in self.patches:
            item.start()
        main.app.dependency_overrides[get_db] = lambda: self.pool
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, client=("127.0.0.1", 1)),
                                       base_url="http://test")
        self.admin_id, self.admin_token = await self.user(superuser=True)

    async def asyncTearDown(self):
        await self.client.aclose()
        main.app.dependency_overrides.clear()
        for item in reversed(self.patches):
            item.stop()
        await self.pool.close()

    async def role(self, permissions, name=None):
        name = name or "custom-" + uuid4().hex
        async with self.pool.acquire() as conn:
            role_id = await conn.fetchval("INSERT INTO roles(name, permissions, is_system) VALUES($1,$2,false) RETURNING id",
                                          name, permissions)
        return role_id, name

    async def user(self, role=None, superuser=False):
        name = "user-" + uuid4().hex
        async with self.pool.acquire() as conn:
            user_id = await conn.fetchval("INSERT INTO users(username,password_hash,is_superuser) VALUES($1,$2,$3) RETURNING id",
                                          name, self.password_hash, superuser)
            if role:
                await conn.execute("INSERT INTO user_roles(user_id,role_id) VALUES($1,$2)", user_id, role[0])
        return user_id, await self.login(name)

    async def login(self, name):
        response = await self.client.post("/api/v1/auth/login", json={"username": name, "password": self.password})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["access_token"]

    async def request(self, method, path, token=None, **kwargs):
        return await self.client.request(method, "/api/v1" + path,
                                         headers={"Authorization": "Bearer " + (token or self.admin_token)}, **kwargs)

    async def assert_revoked(self, token):
        response = await self.request("GET", "/auth/me", token)
        self.assertEqual(response.status_code, 401, response.text)
        # SSE and terminal/screen/shell WebSocket handshakes share this validator.
        self.assertIsNone(await _active_access_token(token))
        response = await self.client.get("/api/v1/remediation/live", params={"token": token})
        self.assertEqual(response.status_code, 401, response.text)

    async def test_role_editor_cannot_grant_permissions_they_do_not_have(self):
        role = await self.role(["roles:write"])
        _, token = await self.user(role)
        for permissions in (["*"], ["jobs:create"], ["roles:*"]):
            with self.subTest(permissions=permissions):
                response = await self.request("PUT", f"/roles/{role[0]}", token, json={"permissions": permissions})
                self.assertEqual(response.status_code, 403, response.text)
        response = await self.request("GET", "/auth/permissions", token)
        self.assertEqual(response.json()["permissions"], ["roles:write"])

    async def test_role_editor_cannot_modify_a_more_privileged_role(self):
        _, token = await self.user(await self.role(["roles:write"]))
        target = await self.role(["*"])
        for body in ({"description": "changed"}, {"permissions": []}):
            response = await self.request("PUT", f"/roles/{target[0]}", token, json=body)
            self.assertEqual(response.status_code, 403, response.text)

    async def test_builtin_role_names_cannot_be_used_to_gain_fallback_permissions(self):
        role = await self.role(["roles:write"])
        _, token = await self.user(role)
        for name in ("admin", "operator", "viewer", "auditor"):
            response = await self.request("PUT", f"/roles/{role[0]}", token, json={"name": name, "permissions": []})
            self.assertEqual(response.status_code, 403, response.text)

    async def test_role_removal_revokes_http_stream_and_websocket_tokens(self):
        role = await self.role(["roles:write", "jobs:read"])
        user_id, token = await self.user(role)
        response = await self.request("DELETE", f"/users/{user_id}/roles/{role[1]}")
        self.assertEqual(response.status_code, 200, response.text)
        await self.assert_revoked(token)
        async with self.pool.acquire() as conn:
            name = await conn.fetchval("SELECT username FROM users WHERE id=$1", user_id)
        fresh = await self.login(name)
        response = await self.request("GET", "/auth/permissions", fresh)
        self.assertEqual(response.json()["permissions"], [])
        self.assertEqual((await self.request("GET", "/auth/me")).status_code, 200)

    async def test_role_permission_change_revokes_every_member(self):
        role = await self.role(["roles:write", "jobs:read"])
        _, first = await self.user(role)
        _, second = await self.user(role)
        response = await self.request("PUT", f"/roles/{role[0]}", first, json={"permissions": ["roles:write"]})
        self.assertEqual(response.status_code, 200, response.text)
        await self.assert_revoked(first)
        await self.assert_revoked(second)

    async def test_role_deletion_revokes_members_before_cascade(self):
        role = await self.role(["jobs:read"])
        _, token = await self.user(role)
        response = await self.request("DELETE", f"/roles/{role[0]}")
        self.assertEqual(response.status_code, 200, response.text)
        await self.assert_revoked(token)

    async def test_role_assignment_revokes_old_snapshot_but_noop_preserves_session(self):
        role = await self.role(["jobs:read"])
        user_id, token = await self.user()
        path = f"/users/{user_id}/roles/{role[1]}"
        self.assertEqual((await self.request("POST", path)).status_code, 200)
        await self.assert_revoked(token)
        async with self.pool.acquire() as conn:
            version = await conn.fetchval("SELECT session_version FROM users WHERE id=$1", user_id)
        self.assertEqual((await self.request("POST", path)).status_code, 200)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT session_version FROM users WHERE id=$1", user_id), version)

    async def test_description_change_preserves_permissions_and_session(self):
        role = await self.role(["roles:write"])
        _, token = await self.user(role)
        response = await self.request("PUT", f"/roles/{role[0]}", token, json={"description": "Updated description"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((await self.request("GET", "/auth/me", token)).status_code, 200)

    async def test_failed_edit_rolls_back_both_permissions_and_revocation(self):
        role = await self.role(["roles:write", "jobs:read"])
        user_id, token = await self.user(role)
        with patch.object(rbac, "log_audit", AsyncMock(side_effect=RuntimeError("audit unavailable"))):
            with self.assertRaises(RuntimeError):
                await self.request("PUT", f"/roles/{role[0]}", token, json={"permissions": ["roles:write"]})
        response = await self.request("GET", "/auth/permissions", token)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(set(response.json()["permissions"]), {"roles:write", "jobs:read"})
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT session_version FROM users WHERE id=$1", user_id), 0)

    async def test_scoped_assignment_cannot_bypass_role_or_admin_protection(self):
        role = await self.role(["roles:write"])
        user_id, token = await self.user(role)
        privileged = await self.role(["*"])
        for role_id, target in ((privileged[0], user_id), (role[0], self.admin_id)):
            response = await self.request("POST", f"/roles/{role_id}/scopes", token, json={"user_id": str(target)})
            self.assertEqual(response.status_code, 403, response.text)

    async def test_user_manager_cannot_assign_admin_or_take_over_an_admin(self):
        await self.role(["*"], name="admin")
        user_id, token = await self.user(await self.role(["users:write"]))
        for method, path, body in (
            ("POST", f"/users/{user_id}/roles/admin", None),
            ("PUT", f"/users/{self.admin_id}", {"is_active": False}),
            ("DELETE", f"/users/{self.admin_id}", None),
            ("POST", f"/users/{self.admin_id}/password", {"new_password": "Changed-test-password-9!"}),
        ):
            with self.subTest(path=path):
                response = await self.request(method, path, token, json=body)
                self.assertEqual(response.status_code, 403, response.text)

    async def agent_scope_key(self, token, scopes=("agent",)):
        response = await self.request("POST", "/api-keys", token, json={"name": "agent", "scopes": list(scopes)})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["key"]

    async def status_with_key(self, key, method, path, **kwargs):
        response = await self.client.request(method, "/api/v1" + path, headers={"X-API-Key": key}, **kwargs)
        return response.status_code

    async def agent_key_statuses(self, key):
        # 404: allowed, but there is no such session
        return [await self.status_with_key(key, "GET", "/terminal/pending/unknown-node"),
                await self.status_with_key(key, "POST", f"/terminal/output/{uuid4()}", json={"output": "x"}),
                await self.status_with_key(key, "GET", "/remediation/jobs")]

    async def test_agent_scope_key_works_while_its_owner_has_the_permissions(self):
        self.assertEqual(await self.agent_key_statuses(await self.agent_scope_key(self.admin_token)), [200, 404, 200])

    async def test_agent_scope_key_loses_the_permissions_its_owner_loses(self):
        admin_role = await self.role(["*"], name="admin")
        viewer_role = await self.role(["jobs:read"])
        for scopes in (("agent",), ("agent", "read"), ("admin",)):
            with self.subTest(scopes=scopes):
                user_id, token = await self.user(admin_role)
                key = await self.agent_scope_key(token, scopes)
                self.assertEqual(await self.agent_key_statuses(key), [200, 404, 200])
                self.assertEqual((await self.request("POST", f"/users/{user_id}/roles/{viewer_role[1]}")).status_code, 200)
                self.assertEqual((await self.request("DELETE", f"/users/{user_id}/roles/admin")).status_code, 200)
                self.assertEqual(await self.agent_key_statuses(key), [403, 403, 200])  # jobs:read is still theirs
                self.assertEqual((await self.request("DELETE", f"/users/{user_id}/roles/{viewer_role[1]}")).status_code, 200)
                self.assertEqual(await self.agent_key_statuses(key), [401, 401, 401])

    async def test_agent_scope_key_ends_with_its_owners_account(self):
        user_id, token = await self.user(superuser=True)
        key = await self.agent_scope_key(token)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE users SET is_active = false WHERE id = $1", user_id)
        self.assertEqual(await self.agent_key_statuses(key), [401, 401, 401])

    async def test_unowned_agent_key_and_the_shared_key_keep_working(self):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO api_keys(user_id, key_hash, name, scopes) VALUES(NULL, $1, 'legacy', '{agent}')",
                               hash_api_key("legacy-key"))
        with patch.object(dependencies, "API_KEY", "shared-key"):
            for key in ("legacy-key", "shared-key"):
                self.assertEqual(await self.agent_key_statuses(key), [200, 404, 403])

    async def test_terminal_output_refuses_a_user_without_the_agent_permission(self):
        _, token = await self.user(await self.role(["jobs:read"]))
        response = await self.request("POST", f"/terminal/output/{uuid4()}", token, json={"output": "x"})
        self.assertEqual(response.status_code, 403, response.text)
