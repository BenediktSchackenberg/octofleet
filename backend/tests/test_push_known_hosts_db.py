"""Imported known_hosts against PostgreSQL: the import keeps an entry once and audits it without comments; the bulk
approval of waiting push jobs approves a matching key (pinned, job queued), stops a contradicting one (failed), queues
a host under a trusted CA for the certificate check, leaves the rest waiting - each decision audited.
TEST_DATABASE_URL must permit CREATE DATABASE."""
import base64
import json
import os
import unittest
import uuid
from pathlib import Path

import asyncpg

import agentless_discovery
import client_push
import push_host_keys
import push_keys
import push_trust
from auth import CurrentUser


def key_line() -> str:
    return push_keys.generate()[1]


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class KnownHosts(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "dknown_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        await agentless_discovery.ensure_schema(self.pool)
        await client_push.ensure_schema(self.pool)
        await push_keys.ensure_schema(self.pool)
        await push_trust.ensure_schema(self.pool)
        await push_host_keys.ensure_schema(self.pool)
        self.user = CurrentUser(id=None, username="admin", permissions=["*"], is_superuser=True)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def waiting_job(self, conn, fqdn: str, host_key: str) -> uuid.UUID:
        host = await conn.fetchval("""INSERT INTO discovery_hosts (source, identity_key, hostname, fqdn)
                                      VALUES ('ad', $2, $1, $2) RETURNING id""", fqdn.split(".")[0], fqdn)
        return await conn.fetchval("""
            INSERT INTO client_push_jobs (host_id, transport, server_url, status, step, host_key, host_fingerprint)
            VALUES ($1, 'ssh', 'https://octofleet.example.com', 'awaiting_host_key', 'host_key_approval', $2, 'SHA256:x')
            RETURNING id
        """, host, host_key)

    async def test_import_and_bulk_approval(self):
        right, wrong, other, ca = key_line(), key_line(), key_line(), key_line()
        text = (f"srv-01.example.com {right} admin@example.com\nsrv-02.example.com {other}\n"
                f"@cert-authority *.ca.example.com {ca}\nsrv-03.example.com ssh-dss AAAA\n")
        first = await client_push.import_known_hosts(client_push.KnownHostsImport(text=text), self.pool, self.user)
        again = await client_push.import_known_hosts(client_push.KnownHostsImport(text=text), self.pool, self.user)
        self.assertEqual(first["added"], {"host": 2, "ca": 1, "revoked": 0})
        self.assertEqual((again["added"], again["alreadyKnown"], first["skippedCount"]), ({"host": 0, "ca": 0, "revoked": 0}, 3, 1))
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM client_push_known_hosts"), 3)
            audit = await conn.fetchval("SELECT details FROM audit_log WHERE action = 'client_push.known_hosts_import' ORDER BY id LIMIT 1")
            self.assertNotIn("admin@example.com", audit)  # comments are never stored or logged
            approved = await self.waiting_job(conn, "srv-01.example.com", right)
            refused = await self.waiting_job(conn, "srv-02.example.com", wrong)
            certified = await self.waiting_job(conn, "srv-04.ca.example.com", wrong)
            unknown = await self.waiting_job(conn, "srv-05.example.com", wrong)
        result = await client_push.approve_known(self.pool, self.user)
        self.assertEqual(result, {"approved": 1, "refused": 1, "queued": 1, "waiting": 1})
        async with self.pool.acquire() as conn:
            states = {row["id"]: (row["status"], row["step"]) for row in await conn.fetch("SELECT id, status, step FROM client_push_jobs")}
            self.assertEqual(states[approved], ("queued", "queued"))
            self.assertEqual(states[refused], ("failed", "host_key_mismatch"))
            self.assertEqual(states[certified], ("queued", "queued"))  # the worker checks its certificate
            self.assertEqual(states[unknown], ("awaiting_host_key", "host_key_approval"))
            pinned = await conn.fetchval("SELECT public_key FROM client_push_host_keys WHERE hostname = 'srv-01.example.com'")
            self.assertEqual(pinned, right)
            audits = [(row["action"], json.loads(row["details"])["target"]) for row in await conn.fetch(
                "SELECT action, details FROM audit_log WHERE action IN ('client_push.trust_host_key', 'client_push.host_key_refused') ORDER BY id")]
            self.assertEqual(sorted(audits), [("client_push.host_key_refused", "srv-02.example.com"),
                                              ("client_push.trust_host_key", "srv-01.example.com")])
            fingerprint = push_trust.fingerprint(base64.b64decode(right.split()[1]))
            self.assertIn(fingerprint, await conn.fetchval(
                "SELECT details FROM audit_log WHERE action = 'client_push.trust_host_key'"))
