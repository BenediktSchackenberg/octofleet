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
        await push_host_keys.store_pin(conn, host, key, client_push.host_key_fingerprint(key), by)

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
        self.assertEqual([r["aliases"] for r in (await self.listing(search="operator"))["rows"]], [["2001:db8::7"]])
        self.assertEqual([r["aliases"] for r in (await self.listing(search="2001:DB8:0::7"))["rows"]], [["2001:db8::7"]])
        fingerprint = client_push.host_key_fingerprint(hand)
        self.assertEqual([r["aliases"] for r in (await self.listing(search=fingerprint[7:20]))["rows"]], [["srv-01.example.com"]])
        self.assertEqual([r["aliases"] for r in (await self.listing(source="ca"))["rows"]], [["*.example.com"]])
        page = await self.listing(limit=3, offset=3)
        self.assertEqual((page["total"], len(page["rows"])), (4, 1))
        summary = await push_host_keys.host_keys_summary(self.pool, self.user)
        self.assertEqual(summary["counts"], {"hand": 2, "first_use": 0, "sshfp": 0, "imported": 1, "ca": 1, "revoked": 0})

        # Forget: the next push to that host asks again
        key_of = {r["aliases"][0]: r["key"] for r in everything["rows"]}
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
        # the record stays on the revoked entry (found by the host it was trusted for); it matches no host by name
        self.assertEqual([r["source"] for r in (await self.listing(search="2001:db8::7"))["rows"]], ["revoked"])
        revoked = (await self.listing(source="revoked"))["rows"]
        self.assertEqual([(r["aliases"], r["fingerprint"], r["users"]) for r in revoked],
                         [(["*"], client_push.host_key_fingerprint(ipv6), ["admin"])])
        self.assertEqual(revoked[0]["former"], {"hosts": ["2001:db8::7"], "trustedBy": [{"source": "hand", "by": "operator"}]})
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT hosts FROM client_push_known_hosts WHERE kind = 'revoked'"), "*")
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
        summary = await push_host_keys.host_keys_summary(self.pool, self.user)
        # stopped by a revoked key: counted as such, not as a key mismatch
        self.assertEqual((summary["mismatchJobs"], summary["revokedJobs"]), (0, 1))
        # trusted and revoked apart: the revoked key is not a trusted one
        self.assertEqual((summary["trusted"], summary["revoked"], summary["total"]), (2, 1, 3))
        # the revoked entry forgotten: the job is still one a revoked key stopped (its own stop reason), and a job
        # stopped by another key is a mismatch
        await push_host_keys.forget_host_keys(push_host_keys.HostKeyAction(keys=[revoked[0]["key"]]), self.pool, self.user)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT host_key_stop FROM client_push_jobs WHERE id = $1", stopped), "revoked")
            await self.pin(conn, "2001:db8::8", key_line(), "admin")
            mismatched = await self.job(conn, "2001:db8::8", "2001:db8::8")
        with mock.patch.object(client_push, "ssh_host_key", lambda *_: (ipv6, client_push.host_key_fingerprint(ipv6))):
            await client_push.process_job(self.pool, mismatched)
        summary = await push_host_keys.host_keys_summary(self.pool, self.user)
        self.assertEqual((summary["mismatchJobs"], summary["revokedJobs"]), (1, 1))
        # each count names its jobs' hosts and links to them; the job list filters by the reason
        self.assertEqual(sorted((j["reason"], j["target"], j["id"]) for j in summary["stoppedJobs"]),
                         [("mismatch", "2001:db8::8", str(mismatched)), ("revoked", "2001:db8::7", str(stopped))])
        for reason, job in (("mismatch", mismatched), ("revoked", stopped)):
            listed = (await client_push.list_jobs(self.pool, self.user, stopped=reason))["jobs"]
            self.assertEqual([j["id"] for j in listed], [str(job)], reason)
        self.assertGreaterEqual(len((await client_push.list_jobs(self.pool, self.user))["jobs"]), 3)

    async def test_a_pin_from_before_last_push_was_recorded_gets_it_from_its_jobs(self):
        key, unused = key_line(), key_line()
        async with self.pool.acquire() as conn:
            await self.pin(conn, "192.0.2.96", key, "admin")
            await self.pin(conn, "192.0.2.97", unused, "admin")
            pushed = await self.job(conn, "192.0.2.96", "192.0.2.96")
            await self.job(conn, "192.0.2.97", "192.0.2.97")  # queued, never installed
            await conn.execute("UPDATE client_push_jobs SET remote_installed_at = now() - interval '1 hour' WHERE id = $1", pushed)
            # as before the column existed: nothing recorded
            await conn.execute("UPDATE client_push_host_keys SET last_push_at = NULL, last_used_at = NULL, "
                               "approved_at = now() - interval '2 hours'")
            await conn.execute("UPDATE client_push_host_key_groups SET last_push_at = NULL, last_used_at = NULL")
        await push_host_keys.ensure_schema(self.pool)
        rows = {r["aliases"][0]: r for r in (await self.listing())["rows"]}
        self.assertIsNotNone(rows["192.0.2.96"]["lastPushAt"])
        self.assertIsNotNone(rows["192.0.2.96"]["lastUsedAt"])
        self.assertIsNone(rows["192.0.2.97"]["lastPushAt"])  # never installed: still never
        async with self.pool.acquire() as conn:
            self.assertEqual(await push_host_keys.backfill_last_push(conn), 0)  # once: nothing left to fill

    async def test_a_bad_row_key_is_refused(self):
        with self.assertRaises(Exception) as caught:
            await push_host_keys.forget_host_keys(push_host_keys.HostKeyAction(keys=["other:x"]), self.pool, self.user)
        self.assertIn("not a host key row", str(caught.exception.detail))

    async def test_one_entry_per_key_and_host_with_its_aliases(self):
        """A Test against srv-01, a push to its FQDN, a push to its address and an imported line for the address:
        four decisions, one entry. A clone with the same key under another name and address stays its own entry; the
        discovery data (a PTR name) and a pattern line join decisions too."""
        key, ptr_key, lab_key = key_line(), key_line(), key_line()
        fingerprint = client_push.host_key_fingerprint(key)
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO discovery_hosts (source, identity_key, ip, details)
                                  VALUES ('probe', 'probe:192.0.2.98', '192.0.2.98', '{"ptr": {"name": "srv-03.example.com"}}')""")
            await client_push.pin_host_key(conn, "SRV-01", key, "admin", None, "discovery_credential", "t", "192.0.2.96")
            await client_push.pin_host_key(conn, "srv-01.example.com", key, "first use", None, "client_push_job", "j", "192.0.2.96")
            await client_push.pin_host_key(conn, "192.0.2.96", key, "operator", None, "client_push_job", "j", "192.0.2.96")
            await client_push.pin_host_key(conn, "srv-02.example.com", key, "admin", None, "client_push_job", "j", "192.0.2.97")
            await client_push.pin_host_key(conn, "srv-03.example.com", ptr_key, "admin", None, "client_push_job", "j", None)
            await client_push.pin_host_key(conn, "db-01.lab.example.com", lab_key, "admin", None, "client_push_job", "j", "192.0.2.99")
        await client_push.import_known_hosts(client_push.KnownHostsImport(
            text=f"192.0.2.96 {key}\n192.0.2.98 {ptr_key}\n*.lab.example.com {lab_key}\n"), self.pool, self.user)
        by_key = (await self.listing(search=fingerprint))["rows"]
        self.assertEqual(sorted(r["aliases"] for r in by_key),
                         [["srv-01", "srv-01.example.com", "192.0.2.96"], ["srv-02.example.com"]])
        srv01 = next(r for r in by_key if "srv-01" in r["aliases"])
        self.assertEqual((srv01["sources"], srv01["users"]), (["hand", "first_use", "imported"], ["admin", "operator"]))
        self.assertEqual(sorted(d["host"] for d in srv01["decisions"]), ["192.0.2.96", "192.0.2.96", "srv-01", "srv-01.example.com"])
        # any alias finds it: a part of the name, the address, the fingerprint
        for search in ("srv-01", "192.0.2.96", fingerprint[7:30]):
            self.assertIn(srv01["key"], [r["key"] for r in (await self.listing(search=search))["rows"]], search)
        self.assertEqual(len((await self.listing(search="srv-0"))["rows"]), 3)
        ptr = (await self.listing(search="192.0.2.98"))["rows"]
        self.assertEqual([r["aliases"] for r in ptr], [["srv-03.example.com", "192.0.2.98"]])
        lab = (await self.listing(search="lab.example.com"))["rows"]
        # the names the check accepts: the pattern and the pinned name - not the address db-01 was read at
        self.assertEqual([r["aliases"] for r in lab], [["*.lab.example.com", "db-01.lab.example.com"]])
        self.assertEqual((await push_host_keys.host_keys_summary(self.pool, self.user))["total"], 4)

        # Forget acts on the whole entry: every pin and the line of srv-01 go, the clone stays
        self.assertEqual(await push_host_keys.forget_host_keys(push_host_keys.HostKeyAction(keys=[srv01["key"]]),
                                                               self.pool, self.user), {"forgotten": 1})
        async with self.pool.acquire() as conn:
            left = await conn.fetch("SELECT hostname FROM client_push_host_keys WHERE fingerprint = $1", fingerprint)
            lines = await conn.fetchval("SELECT count(*) FROM client_push_known_hosts WHERE fingerprint = $1", fingerprint)
        self.assertEqual(([r["hostname"] for r in left], lines), (["srv-02.example.com"], 0))
        # Revoke the shared key: the clone's entry goes too; the record names every host and way it was trusted
        clone = (await self.listing(search=fingerprint))["rows"]
        await push_host_keys.revoke_host_keys(push_host_keys.HostKeyAction(keys=[clone[0]["key"]]), self.pool, self.user)
        record = (await self.listing(search="srv-02.example.com"))["rows"]
        self.assertEqual([(r["kind"], r["former"]) for r in record],
                         [("revoked", {"hosts": ["srv-02.example.com"], "trustedBy": [{"source": "hand", "by": "admin"}]})])
        self.assertEqual(len((await self.listing(search="192.0.2.96"))["rows"]), 0)  # forgotten before: not in the record
        # the startup pass groups decisions that have no entry (yet)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE client_push_host_keys SET group_id = NULL")
            await conn.execute("DELETE FROM client_push_host_key_groups")
        await push_host_keys.ensure_schema(self.pool)
        self.assertEqual((await self.listing())["total"], 3)  # the revoked key, the PTR host, the lab host
        # an entry made by an older version is made again once, at the start (its aliases by today's rule)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE client_push_host_key_groups SET version = 1, aliases = '{stale}' WHERE kind = 'host'")
        await push_host_keys.ensure_schema(self.pool)
        self.assertNotIn(["stale"], [r["aliases"] for r in (await self.listing())["rows"]])
