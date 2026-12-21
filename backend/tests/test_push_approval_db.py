"""How a host key gets approved, against PostgreSQL: trust on first use is off by default (the job waits and one
event says so), on it pins the first key ("first use", listed and audited) and a later other key stops the job;
SSHFP approves only with a DNSSEC-validated answer; a waiting job is reminded once a day and expires at its
deadline; the account Test offers the approval and goes on after it. TEST_DATABASE_URL must permit CREATE DATABASE."""
import base64
import hashlib
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import asyncpg

import agentless_discovery
import alert_notify
import client_push
import discovered
import discovered_systems
import discovery_classify
import discovery_status
import os_eol
import oui
import push_host_keys
import push_keys
import push_sshfp
import push_trust
import push_waiting
from auth import CurrentUser


def key_line() -> str:
    return push_keys.generate()[1]


def sshfp_of(line: str) -> list:
    return [(4, 2, hashlib.sha256(base64.b64decode(line.split()[1])).digest())]


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class Approval(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "dapproval_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (agentless_discovery, client_push, push_keys, push_trust, push_host_keys, push_waiting,
                       discovery_status, oui, os_eol, discovered, discovered_systems, discovery_classify):
            await module.ensure_schema(self.pool)
        self.user = CurrentUser(id=None, username="admin", permissions=["*"], is_superuser=True)
        self.events = []

        async def trigger(_pool, event, data):
            self.events.append((event, data))
        patches = [mock.patch.object(alert_notify, "trigger_alert", trigger),
                   mock.patch.object(client_push, "ssh_host_key_offer", lambda *_: (None, None, None)),
                   mock.patch.object(push_sshfp, "query", lambda _name: (False, []))]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        push_waiting._next_check = datetime.min.replace(tzinfo=timezone.utc)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def account(self, first_use=None) -> uuid.UUID:
        async with self.pool.acquire() as conn:
            account = await conn.fetchval("""INSERT INTO discovery_credentials (name, kind, username, secret, auth)
                                             VALUES ($1, 'ssh', 'octofleet-push', '\\x00', 'key') RETURNING id""",
                                          f"push-{uuid.uuid4().hex[:6]}")
        if first_use is not None:
            await agentless_discovery.update_credential(account, agentless_discovery.CredentialUpdate(trustFirstUse=first_use),
                                                        self.pool, self.user)
        return account

    async def job(self, account, host: str) -> uuid.UUID:
        async with self.pool.acquire() as conn:
            row = await conn.fetchval("""INSERT INTO discovery_hosts (source, identity_key, hostname, fqdn, ip)
                                         VALUES ('manual', $1, $2, $1, '10.0.0.21') ON CONFLICT (identity_key) DO UPDATE
                                         SET hostname = EXCLUDED.hostname RETURNING id""", host, host.split(".")[0])
            return await conn.fetchval("""INSERT INTO client_push_jobs (host_id, credential_id, transport, server_url)
                                          VALUES ($1, $2, 'ssh', 'https://octofleet.example.com') RETURNING id""", row, account)

    async def push(self, job_id, key):
        fingerprint = client_push.host_key_fingerprint(key)
        with mock.patch.object(client_push, "ssh_host_key", lambda *_: (key, fingerprint)), \
                mock.patch.object(client_push, "run_ssh", lambda *_, **__: None):
            await client_push.process_job(self.pool, job_id)
        async with self.pool.acquire() as conn:
            return await conn.fetchrow("SELECT status, step, error FROM client_push_jobs WHERE id = $1", job_id)

    async def test_first_use_is_off_by_default_the_job_waits_and_says_so(self):
        account = await self.account()
        listed = await agentless_discovery.list_credentials(self.pool, self.user)
        self.assertIs(next(c for c in listed["credentials"] if c["id"] == str(account))["trustFirstUse"], False)
        state = await self.push(await self.job(account, "srv-01.example.com"), key_line())
        self.assertEqual(state["status"], "awaiting_host_key")
        self.assertEqual([event for event, _ in self.events], ["client_push_host_key_waiting"])
        self.assertIn("srv-01.example.com waits for an approval", self.events[0][1]["message"])
        waiting = await push_waiting.waiting(self.pool, self.user)
        self.assertEqual((waiting["count"], waiting["jobs"][0]["target"]), (1, "srv-01.example.com"))

    async def test_first_use_pins_the_first_key_and_a_later_other_key_stops(self):
        account = await self.account(first_use=True)
        first = key_line()
        state = await self.push(await self.job(account, "srv-02.example.com"), first)
        self.assertNotEqual(state["status"], "awaiting_host_key")
        rows = (await push_host_keys.list_host_keys(search="srv-02", source=None, key_type=None, sort="date", limit=50, offset=0,
                                                    db=self.pool, _user=self.user))["rows"]
        self.assertEqual([(r["source"], r["by"]) for r in rows], [("first_use", None)])
        async with self.pool.acquire() as conn:
            via = await conn.fetchval("SELECT details::jsonb->>'via' FROM audit_log WHERE action = 'client_push.trust_host_key'")
        self.assertEqual(via, "first use")
        later = await self.push(await self.job(account, "srv-02.example.com"), key_line())
        self.assertEqual((later["status"], later["step"]), ("failed", "host_key_mismatch"))
        self.assertIn("does not match the key approved automatically on first use", later["error"])

    async def test_a_test_and_a_push_are_told_apart_and_both_count_as_use(self):
        """A Test against SRV-07 pins the key "by a Test" and counts as its use (last test); the push to the FQDN pins
        it "by a push" in the same entry, and its successful login sets last push - for the pin it matched."""
        account = await self.account(first_use=True)
        key = key_line()
        job = await self.job(account, "srv-07.example.com")
        login = mock.patch.object(client_push, "login_of", lambda _row: client_push.Login("password", b"example"))
        with login, mock.patch.object(client_push, "ssh_host_key", lambda *_: (key, client_push.host_key_fingerprint(key))), \
                mock.patch.object(client_push, "test_connection", lambda *_: None):
            result = await client_push.test_credential(account, client_push.CredentialTest(target="SRV-07"), self.pool, self.user)
        self.assertTrue(result["ok"], result)

        async def entry():
            rows = (await push_host_keys.list_host_keys(search="srv-07", source=None, key_type=None, sort="date", limit=50,
                                                        offset=0, db=self.pool, _user=self.user))["rows"]
            self.assertEqual(len(rows), 1, rows)
            return rows[0]
        tested = await entry()
        self.assertEqual([(d["host"], d["source"], d["origin"]) for d in tested["decisions"]], [("srv-07", "first_use", "test")])
        self.assertIsNotNone(tested["lastTestAt"])
        self.assertIsNone(tested["lastPushAt"])
        with login:
            state = await self.push(job, key)
        self.assertEqual(state["status"], "waiting_for_agent")
        pushed = await entry()
        self.assertEqual(sorted((d["host"], d["origin"]) for d in pushed["decisions"]),
                         [("srv-07", "test"), ("srv-07.example.com", "push")])
        # the names the check accepts: the two pinned names - not the address they were read at (no pin of it)
        self.assertEqual(pushed["aliases"], ["srv-07", "srv-07.example.com"])
        self.assertIsNotNone(pushed["lastPushAt"])
        self.assertEqual(pushed["lastTestAt"], tested["lastTestAt"])
        async with self.pool.acquire() as conn:
            used = dict(await conn.fetch("SELECT hostname, last_push_at IS NOT NULL FROM client_push_host_keys"))
            # another key for the same name is no use of the pinned one
            await push_host_keys.mark_used(conn, "srv-07", "push", key_line())
            self.assertIsNone(await conn.fetchval("SELECT last_push_at FROM client_push_host_keys WHERE hostname = 'srv-07'"))
        self.assertEqual(used, {"srv-07": False, "srv-07.example.com": True})

    async def test_a_name_is_trusted_by_the_pin_of_its_address(self):
        """As OpenSSH's CheckHostIP: the key was pinned for 192.0.2.96 only. A Test by the FQDN and by the short name
        (both resolve to 192.0.2.96 in the discovery data) present the same key: trusted, each name pinned too
        (audited), one entry with the three names. A host that presents another key at that address, or a name
        whose own pin disagrees with its address's pin, stops."""
        account = await self.account()
        key = key_line()
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO discovery_hosts (source, identity_key, hostname, fqdn, ip)
                                  VALUES ('neighbor', 'neighbor:mon', 'mon-01', 'mon-01.example.com', '192.0.2.96')""")
            await client_push.pin_host_key(conn, "192.0.2.96", key, "admin", None, "discovery_credential", "t", "192.0.2.96",
                                           "test")
        def entries():
            return push_host_keys.list_host_keys(search=None, source=None, key_type=None, sort="date", limit=50,
                                                 offset=0, db=self.pool, _user=self.user)
        # before: the page lists the names the address pin accepts - the discovery data's names of that address
        self.assertEqual([r["aliases"] for r in (await entries())["rows"]],
                         [["mon-01", "mon-01.example.com", "192.0.2.96"]])
        connected = []

        async def test(target, presented):
            with mock.patch.object(client_push, "ssh_host_key", lambda *_: (presented, client_push.host_key_fingerprint(presented))), \
                    mock.patch.object(client_push, "login_of", lambda _c: None), \
                    mock.patch.object(client_push, "test_connection", lambda *args: connected.append((args[1], args[4]))):
                return await client_push.test_credential(account, client_push.CredentialTest(target=target), self.pool,
                                                         self.user)
        for target in ("mon-01.example.com", "MON-01"):
            result = await test(target, key)
            self.assertTrue(result["ok"], (target, result))
        self.assertEqual(connected, [("192.0.2.96", key), ("192.0.2.96", key)])
        rows = (await entries())["rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["aliases"], ["mon-01", "mon-01.example.com", "192.0.2.96"])
        self.assertEqual(sorted((d["host"], d["source"], d["by"], d["origin"], d["address"]) for d in rows[0]["decisions"]),
                         [("192.0.2.96", "hand", "admin", "test", None),
                          ("mon-01", "hand", "admin", "address", "192.0.2.96"),
                          ("mon-01.example.com", "hand", "admin", "address", "192.0.2.96")])
        # pins made so before this was recorded (origin 'test', entries of version 2): found by their audit entry
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE client_push_host_keys SET pinned_in = 'test'")
            await conn.execute("UPDATE client_push_host_key_groups SET version = 2")
        await push_host_keys.ensure_schema(self.pool)
        self.assertEqual(sorted((d["host"], d["origin"]) for d in (await entries())["rows"][0]["decisions"]),
                         [("192.0.2.96", "test"), ("mon-01", "address"), ("mon-01.example.com", "address")])
        async with self.pool.acquire() as conn:
            audits = await conn.fetch("""SELECT details::jsonb->>'target' AS target, details::jsonb->>'via' AS via FROM audit_log
                                          WHERE action = 'client_push.trust_host_key' ORDER BY "timestamp", id""")
        self.assertEqual([(a["target"], a["via"]) for a in audits][1:],
                         [("mon-01.example.com", "the pin of its address 192.0.2.96"),
                          ("MON-01", "the pin of its address 192.0.2.96")])
        # another key at the address: refused for the name (no pin of its own) and for the address
        other = key_line()
        for target in ("mon-01.example.com", "192.0.2.96"):
            refused = await test(target, other)
            self.assertFalse(refused["ok"], target)
            self.assertIn("was refused", refused["error"])
        async with self.pool.acquire() as conn:  # a name without a pin of its own: its address's pin decides
            await conn.execute("DELETE FROM client_push_host_keys WHERE hostname = 'mon-01.example.com'")
        self.assertIn("pinned for its address 192.0.2.96", (await test("mon-01.example.com", other))["error"])
        # a name whose own pin disagrees with its address's pin stops, even when the name's key is presented
        async with self.pool.acquire() as conn:
            await push_host_keys.store_pin(conn, "mon-01.example.com", other, client_push.host_key_fingerprint(other), "admin")
        stopped = await test("mon-01.example.com", other)
        self.assertFalse(stopped["ok"])
        self.assertIn("does not match the key pinned for its address 192.0.2.96", stopped["error"])

    async def test_sshfp_counts_only_when_validated(self):
        account = await self.account()
        key = key_line()
        with mock.patch.object(push_sshfp, "query", lambda _name: (False, sshfp_of(key))):
            state = await self.push(await self.job(account, "srv-03.example.com"), key)
        self.assertEqual(state["status"], "awaiting_host_key")
        with mock.patch.object(push_sshfp, "query", lambda _name: (True, sshfp_of(key))):
            state = await self.push(await self.job(account, "srv-04.example.com"), key)
            self.assertNotEqual(state["status"], "awaiting_host_key")
            stopped = await self.push(await self.job(account, "srv-05.example.com"), key_line())
        self.assertEqual((stopped["status"], stopped["step"]), ("failed", "host_key_mismatch"))
        self.assertIn("SSHFP records of srv-05.example.com", stopped["error"])
        rows = (await push_host_keys.list_host_keys(search="srv-04", source="sshfp", key_type=None, sort="date", limit=50, offset=0,
                                                    db=self.pool, _user=self.user))["rows"]
        self.assertEqual(len(rows), 1)

    async def test_a_waiting_job_is_reminded_daily_and_expires_at_its_deadline(self):
        account = await self.account()
        job = await self.job(account, "srv-06.example.com")
        await self.push(job, key_line())
        now = datetime.now(timezone.utc)
        self.assertEqual(await push_waiting.tick(self.pool, now + timedelta(hours=2)), {"expired": 0, "reminded": 0})
        push_waiting._next_check = datetime.min.replace(tzinfo=timezone.utc)
        self.assertEqual(await push_waiting.tick(self.pool, now + timedelta(days=1, minutes=1)), {"expired": 0, "reminded": 1})
        self.assertIn("still waits", self.events[-1][1]["message"])
        push_waiting._next_check = datetime.min.replace(tzinfo=timezone.utc)
        self.assertEqual(await push_waiting.tick(self.pool, now + timedelta(days=8)), {"expired": 1, "reminded": 0})
        self.assertEqual(self.events[-1][0], "client_push_host_key_expired")
        async with self.pool.acquire() as conn:
            state = await conn.fetchrow("SELECT status, step, error FROM client_push_jobs WHERE id = $1", job)
        self.assertEqual(tuple(state), ("failed", "host_key_expired", "Expired: the host key was never approved"))

    async def test_the_account_test_offers_the_approval_and_goes_on_after_it(self):
        account = await self.account()
        key = key_line()
        fingerprint = client_push.host_key_fingerprint(key)
        request = client_push.CredentialTest(target="10.0.0.31")
        connected = []
        with mock.patch.object(client_push, "ssh_host_key", lambda *_: (key, fingerprint)), \
                mock.patch.object(client_push, "login_of", lambda _c: None), \
                mock.patch.object(client_push, "test_connection", lambda *args: connected.append(args[4]) or "192.0.2.4"):
            first = await client_push.test_credential(account, request, self.pool, self.user)
            self.assertEqual(first["ok"], False)
            self.assertEqual(first["hostKey"], {"target": "10.0.0.31", "address": "10.0.0.31", "fingerprint": fingerprint})
            with self.assertRaises(Exception) as wrong:
                await client_push.approve_test_host_key(account, client_push.TestHostKeyApproval(
                    target="10.0.0.31", fingerprint="SHA256:other"), self.pool, self.user)
            self.assertEqual(wrong.exception.status_code, 400)
            approved = await client_push.approve_test_host_key(account, client_push.TestHostKeyApproval(
                target="10.0.0.31", fingerprint=fingerprint), self.pool, self.user)
            self.assertEqual(approved, {"approved": True, "fingerprint": fingerprint})
            again = await client_push.test_credential(account, request, self.pool, self.user)
        self.assertEqual(again["ok"], True)
        self.assertEqual(connected, [key])  # the login used the pinned key

    async def test_after_a_refused_host_key_the_action_follows_the_current_key_state(self):
        """A job stopped by a revoked key: Check host keys, not Retry now. The revoked key forgotten: Retry now. Revoked
        once more: Check host keys again - the current state decides, not what happened since the stop. Another key
        pinned for the host's address refuses too; that pin forgotten, a retry may pass."""
        refused_key, other = key_line(), key_line()
        async with self.pool.acquire() as conn:
            host = await conn.fetchval("""INSERT INTO discovery_hosts (identity_key, source, ip, last_seen)
                                          VALUES ('manual:192.0.2.61', 'manual', '192.0.2.61', now()) RETURNING id""")
            account = await conn.fetchval("""INSERT INTO discovery_credentials (name, kind, username, secret)
                                             VALUES ('Example', 'ssh', 'svc-octofleet', '\\x00') RETURNING id""")
            job = await conn.fetchval("""INSERT INTO client_push_jobs (host_id, credential_id, transport, server_url, status, step,
                                         error, host_key, updated_at, host_key_stop)
                VALUES ($1, $2, 'ssh', 'https://octofleet.example.com', 'failed', 'host_key_mismatch', 'refused', $3,
                        now() - interval '1 minute', 'revoked') RETURNING id""", host, account, refused_key)
            await client_push.pin_host_key(conn, "192.0.2.61", refused_key, "admin", None, "client_push_job", "j")

        async def offered():
            listed = [j for j in (await client_push.list_jobs(self.pool, self.user))["jobs"] if j["id"] == str(job)]
            row = await discovered.list_discovered(source=None, os_name=None, ou=None, search="192.0.2.61", kind=None,
                                                   include_ignored=True, include_stale=True, limit=10, offset=0,
                                                   db=self.pool, _user=self.user)
            self.assertEqual(row["rows"][0]["push"]["trust_changed"], listed[0]["trust_changed"])  # one rule
            return listed[0]["trust_changed"]

        async def act(action, key_of):
            entry = next(r["key"] for r in (await push_host_keys.list_host_keys(
                search=client_push.host_key_fingerprint(key_of), source=None, key_type=None, sort="date", limit=50,
                offset=0, db=self.pool, _user=self.user))["rows"])
            await action(push_host_keys.HostKeyAction(keys=[entry]), self.pool, self.user)
        await act(push_host_keys.revoke_host_keys, refused_key)
        self.assertIs(await offered(), False)
        # the Client push line counts a job a revoked key stopped apart from a key mismatch
        summary = await push_host_keys.host_keys_summary(self.pool, self.user)
        self.assertEqual((summary["mismatchJobs"], summary["revokedJobs"]), (0, 1))
        with self.assertRaises(client_push.HTTPException) as refused:
            await client_push.retry_now(job, self.pool, self.user)
        self.assertEqual(refused.exception.status_code, 409)
        self.assertIn("still refused", refused.exception.detail)
        await act(push_host_keys.forget_host_keys, refused_key)  # the revoked entry forgotten: the refusal taken back
        self.assertIs(await offered(), True)
        # ... but the job was stopped by a revoked key: it stays counted so, not as a key mismatch
        summary = await push_host_keys.host_keys_summary(self.pool, self.user)
        self.assertEqual((summary["mismatchJobs"], summary["revokedJobs"]), (0, 1))
        async with self.pool.acquire() as conn:  # trusted once more by hand, then revoked again
            await client_push.pin_host_key(conn, "192.0.2.61", refused_key, "admin", None, "client_push_job", "j")
        await act(push_host_keys.revoke_host_keys, refused_key)
        self.assertIs(await offered(), False)
        await act(push_host_keys.forget_host_keys, refused_key)
        async with self.pool.acquire() as conn:  # another key pinned for the address: still refused
            await client_push.pin_host_key(conn, "192.0.2.61", other, "admin", None, "client_push_job", "j")
        self.assertIs(await offered(), False)
        await act(push_host_keys.forget_host_keys, other)
        self.assertIs(await offered(), True)
        self.assertEqual(await client_push.retry_now(job, self.pool, self.user), {"status": "queued"})
