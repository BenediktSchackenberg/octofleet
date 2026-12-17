"""Trusted host keys against PostgreSQL: one paged list of every decision (pins approved by hand, imported lines,
host CAs, revoked keys) with search (also an IPv6 address) and filters; Forget makes the next push ask again,
Revoke makes it stop with "was refused"; both audited. TEST_DATABASE_URL must permit CREATE DATABASE."""
import json
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock

import asyncpg

import agentless_discovery
import client_push
import push_host_keys
import push_keys
import push_trust
import push_waiting
from auth import CurrentUser


def key_line() -> str:
    return push_keys.generate()[1]


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class HostKeys(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "dhostkeys_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (agentless_discovery, client_push, push_keys, push_trust, push_host_keys, push_waiting):
            await module.ensure_schema(self.pool)
        self.user = CurrentUser(id=None, username="admin", permissions=["*"], is_superuser=True)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def pin(self, conn, host: str, key: str, by: str) -> None:
        await conn.execute("INSERT INTO client_push_host_keys (hostname, public_key, fingerprint, approved_by) VALUES ($1, $2, $3, $4)",
                           host, key, client_push.host_key_fingerprint(key), by)

    async def job(self, conn, host: str, ip: str) -> uuid.UUID:
        credential = await conn.fetchval("""INSERT INTO discovery_credentials (name, kind, username, secret, auth)
                                            VALUES ($1, 'ssh', 'octofleet-push', '\\x00', 'key') RETURNING id""", f"push-{uuid.uuid4().hex[:6]}")
        row = await conn.fetchval("""INSERT INTO discovery_hosts (source, identity_key, hostname, ip) VALUES ('manual', $1, $1, $2)
                                     RETURNING id""", host, ip)
        return await conn.fetchval("""INSERT INTO client_push_jobs (host_id, credential_id, transport, server_url)
                                      VALUES ($1, $2, 'ssh', 'https://octofleet.example.com') RETURNING id""", row, credential)

    async def listing(self, **args):
        defaults = {"search": None, "source": None, "key_type": None, "sort": "date", "limit": 50, "offset": 0}
        return await push_host_keys.list_host_keys(**{**defaults, **args}, db=self.pool, _user=self.user)

    async def test_the_list_forget_and_revoke(self):
        hand, ipv6, imported, ca = key_line(), key_line(), key_line(), key_line()
        async with self.pool.acquire() as conn:
            await self.pin(conn, "srv-01.example.com", hand, "admin")
            await self.pin(conn, "2001:db8::7", ipv6, "operator")
        await client_push.import_known_hosts(client_push.KnownHostsImport(
            text=f"srv-02.example.com {imported}\n@cert-authority *.example.com {ca}\n"), self.pool, self.user)
        everything = await self.listing()
        self.assertEqual(everything["total"], 4)
        self.assertEqual(sorted(r["source"] for r in everything["rows"]), ["ca", "hand", "hand", "imported"])
        self.assertEqual(everything["keyTypes"], ["ssh-ed25519"])
        # search by user, by an IPv6 address in any notation, by fingerprint; filter; paging
        self.assertEqual([r["hosts"] for r in (await self.listing(search="operator"))["rows"]], ["2001:db8::7"])
        self.assertEqual([r["hosts"] for r in (await self.listing(search="2001:DB8:0::7"))["rows"]], ["2001:db8::7"])
        fingerprint = client_push.host_key_fingerprint(hand)
        self.assertEqual([r["hosts"] for r in (await self.listing(search=fingerprint[7:20]))["rows"]], ["srv-01.example.com"])
        self.assertEqual([r["hosts"] for r in (await self.listing(source="ca"))["rows"]], ["*.example.com"])
        page = await self.listing(limit=3, offset=3)
        self.assertEqual((page["total"], len(page["rows"])), (4, 1))
        summary = await push_host_keys.host_keys_summary(self.pool, self.user)
        self.assertEqual(summary["counts"], {"hand": 2, "first_use": 0, "sshfp": 0, "imported": 1, "ca": 1, "revoked": 0})

        # Forget: the next push to that host asks again
        key_of = {r["hosts"]: r["key"] for r in everything["rows"]}
        self.assertEqual(await push_host_keys.forget_host_keys(push_host_keys.HostKeyAction(keys=[key_of["srv-01.example.com"]]),
                                                               self.pool, self.user), {"forgotten": 1})
        async with self.pool.acquire() as conn:
            asked = await self.job(conn, "srv-01.example.com", "10.0.0.21")
        no_certificate = mock.patch.object(client_push, "ssh_host_key_offer", lambda *_: (hand, fingerprint, None))
        with mock.patch.object(client_push, "ssh_host_key", lambda *_: (hand, fingerprint)), no_certificate:
            await client_push.process_job(self.pool, asked)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT status FROM client_push_jobs WHERE id = $1", asked), "awaiting_host_key")

        # Revoke: an @revoked entry, the pin goes, a push stops with "was refused"
        self.assertEqual(await push_host_keys.revoke_host_keys(push_host_keys.HostKeyAction(keys=[key_of["2001:db8::7"]]),
                                                               self.pool, self.user), {"revoked": 1})
        self.assertEqual([r["source"] for r in (await self.listing(search="2001:db8::7"))["rows"]], [])
        revoked = (await self.listing(source="revoked"))["rows"]
        self.assertEqual([(r["hosts"], r["fingerprint"]) for r in revoked], [("*", client_push.host_key_fingerprint(ipv6))])
        async with self.pool.acquire() as conn:
            stopped = await self.job(conn, "2001:db8::7", "2001:db8::7")
        with mock.patch.object(client_push, "ssh_host_key", lambda *_: (ipv6, client_push.host_key_fingerprint(ipv6))):
            await client_push.process_job(self.pool, stopped)
        async with self.pool.acquire() as conn:
            state = await conn.fetchrow("SELECT status, step, error FROM client_push_jobs WHERE id = $1", stopped)
            self.assertEqual((state["status"], state["step"]), ("failed", "host_key_mismatch"))
            self.assertIn("was refused: the host key is revoked", state["error"])
            audits = {row["action"]: json.loads(row["details"]) for row in await conn.fetch(
                "SELECT action, details FROM audit_log WHERE action LIKE 'client_push.%_host_key' ORDER BY id")}
        self.assertEqual(audits["client_push.forget_host_key"]["hosts"], ["srv-01.example.com"])
        self.assertEqual(audits["client_push.revoke_host_key"]["fingerprints"], [client_push.host_key_fingerprint(ipv6)])
        self.assertEqual((await push_host_keys.host_keys_summary(self.pool, self.user))["mismatchJobs"], 1)

    async def test_a_bad_row_key_is_refused(self):
        with self.assertRaises(Exception) as caught:
            await push_host_keys.forget_host_keys(push_host_keys.HostKeyAction(keys=["other:x"]), self.pool, self.user)
        self.assertIn("not a host key row", str(caught.exception.detail))
