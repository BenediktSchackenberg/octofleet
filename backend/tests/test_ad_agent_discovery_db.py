"""AD discovery through a domain-joined agent (ad_agent_discovery.py, issue #610) on a real database: the policy
grants a scan to one node at a time (lease with owner and expiry, the second node only while the first is offline),
batches are idempotent and only their scan's node may post them, the cursor moves only with the last batch, a full
scan removes what is gone (never on an empty result), failures are readable, source changes are audited, and the
schema upgrades from v0.8.1 and v0.12.1 without touching existing data."""
import asyncio
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import asyncpg
from fastapi import HTTPException

import ad_agent_discovery as ad
import agentless_discovery
from auth import CurrentUser

BACKEND = Path(__file__).parents[1]
AGENT = CurrentUser("system", "system", ["inventory:write"])
ADMIN = CurrentUser(str(uuid.uuid4()), "test-admin", ["settings:write", "settings:read", "nodes:read"])
DC1 = {"name": "dc1.contoso.test", "invocationId": "6f1e9c2a-0b7d-4e55-9a51-1c2d3e4f5a6b", "highestCommittedUsn": 5000}
DC2 = {"name": "dc2.contoso.test", "invocationId": "0a0b0c0d-1111-2222-3333-444455556666", "highestCommittedUsn": 9000}


def filetime(dt: datetime) -> int:
    return int((dt - datetime(1601, 1, 1, tzinfo=timezone.utc)).total_seconds() * 10_000_000)


def computer(i: int, usn: int = 100, guid: str | None = None) -> dict:
    now = datetime.now(timezone.utc)
    return {"guid": guid or str(uuid.UUID(int=i + 1)), "name": f"PC-{i:05d}", "dnsHostName": f"pc-{i:05d}.contoso.test",
            "operatingSystem": "Windows 11 Enterprise", "lastLogonTimestamp": filetime(now),
            "pwdLastSet": filetime(now), "usnChanged": usn,
            "distinguishedName": f"CN=PC-{i:05d},OU=Workstations,DC=contoso,DC=test"}


class Db(unittest.IsolatedAsyncioTestCase):
    schema = "current"

    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "adagent_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name,
                                              min_size=1, max_size=6)
        async with self.pool.acquire() as conn:
            if self.schema == "current":
                await conn.execute((BACKEND / "schema-full.sql").read_text())
            else:
                await conn.execute((BACKEND / "tests/fixtures/schema_v0_8_1_discovery_tables.sql").read_text())

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def start(self):
        if self.schema == "current":  # the admin of the audit rows (audit_log.user_id references users)
            await self.pool.execute("INSERT INTO users (id, username, password_hash) VALUES ($1, 'test-admin', 'x') "
                                    "ON CONFLICT DO NOTHING", uuid.UUID(ADMIN.id))
        for _ in range(2):  # startup runs it on every start
            await agentless_discovery.ensure_schema(self.pool)
            await ad.ensure_schema(self.pool)

    async def node(self, hostname: str, online: bool = True, joined: bool = True) -> uuid.UUID:
        seen = datetime.now(timezone.utc) - (timedelta(seconds=10) if online else timedelta(hours=2))
        async with self.pool.acquire() as conn:
            node_id = await conn.fetchval("INSERT INTO nodes (node_id, hostname, last_seen) VALUES ($1, $1, $2) "
                                          "RETURNING id", hostname, seen)
            await conn.execute("INSERT INTO system_current (node_id, is_domain_joined, domain) VALUES ($1, $2, $3)",
                               node_id, joined, "contoso.test" if joined else None)
        return node_id

    async def set_online(self, node_id, online: bool):
        seen = datetime.now(timezone.utc) - (timedelta(seconds=10) if online else timedelta(hours=2))
        await self.pool.execute("UPDATE nodes SET last_seen = $2 WHERE id = $1", node_id, seen)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class AgentDiscovery(Db):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.start()
        self.a = await self.node("WS-A")
        self.b = await self.node("WS-B")
        created = await ad.create_agent_source(ad.AgentSourceCreate(
            name="contoso", nodeIds=[self.a, self.b], baseDns=["OU=Workstations,DC=contoso,DC=test"],
            enabled=True), self.pool, ADMIN)
        self.source = uuid.UUID(created["id"])

    async def policy(self, node: str):
        return await ad.agent_policy(node, self.pool, AGENT)

    async def batch(self, grant: dict, node: str, seq: int, objects: list, final=False, full=True, dc=DC1, **kw):
        body = ad.Batch(nodeId=node, sourceId=grant["sourceId"], scanId=grant["scanId"], token=grant["token"],
                        seq=seq, final=final, full=full, dc=dc, objects=objects, **kw)
        return await ad.ingest_batch(body, self.pool, AGENT)

    async def state(self):
        return await self.pool.fetchrow("SELECT * FROM discovery_agent_state WHERE source_id = $1", self.source)

    async def hosts(self):
        return await self.pool.fetch("SELECT * FROM discovery_hosts WHERE source_id = $1 ORDER BY object_guid",
                                     self.source)

    async def full_scan(self, node="WS-A", objects=None, dc=DC1):
        grant = (await self.policy(node))["scan"]
        objects = objects if objects is not None else [computer(i) for i in range(3)]
        await self.batch(grant, node, 1, objects, final=True, full=True, dc=dc, durationMs=12)
        return grant

    async def make_due(self):
        await self.pool.execute("UPDATE discovery_sources SET last_run_at = now() - interval '2 hours' WHERE id = $1",
                                self.source)

    # ------------------------------------------------------------------------------------------------ policy

    async def test_no_policy_for_unknown_or_unassigned_nodes(self):
        self.assertFalse((await self.policy("NOT-A-NODE"))["enabled"])
        await self.node("WS-OTHER")
        answer = await self.policy("WS-OTHER")
        self.assertEqual((answer["enabled"], answer["pollSeconds"]), (False, ad.POLL_IDLE_SECONDS))

    async def test_first_online_node_gets_the_scan_with_settings(self):
        answer = await self.policy("WS-A")
        grant = answer["scan"]
        self.assertTrue(answer["enabled"])
        self.assertEqual(grant["baseDns"], ["OU=Workstations,DC=contoso,DC=test"])
        self.assertEqual((grant["fullRequired"], grant["fullReason"], grant["cursor"]), (True, "first", None))
        self.assertEqual((grant["pageSize"], grant["batchMaxObjects"], grant["batchMaxBytes"]), (1000, 500, 262144))
        stored = await self.pool.fetchval("SELECT token_hash FROM discovery_agent_scans WHERE id = $1",
                                          uuid.UUID(grant["scanId"]))
        self.assertNotEqual(stored, grant["token"])  # only the hash is stored
        # never both at once: the second node gets nothing while the first holds the lease or is online
        self.assertIsNone((await self.policy("WS-B"))["scan"])
        listed = await ad.list_agent_sources(self.pool, ADMIN)
        self.assertNotIn(grant["token"], str(listed))
        self.assertEqual(listed["sources"][0]["scanningNode"], "WS-A")

    async def test_second_node_only_while_the_first_is_offline(self):
        await self.full_scan("WS-A")
        await self.make_due()
        self.assertIsNone((await self.policy("WS-B"))["scan"], "the first node is online")
        await self.set_online(self.a, False)
        grant = (await self.policy("WS-B"))["scan"]
        self.assertEqual((grant["fullRequired"], grant["fullReason"]), (True, "failover"))
        self.assertEqual(grant["cursor"]["dc"], DC1["name"])
        with self.assertRaises(HTTPException) as delta:
            await self.batch(grant, "WS-B", 1, [computer(1)], final=True, full=False)
        self.assertEqual(delta.exception.status_code, 409, "a failover never runs a delta")

    async def test_concurrent_asks_grant_one_lease(self):
        await self.set_online(self.a, False)
        await self.pool.execute("UPDATE discovery_sources SET scan_requested = true WHERE id = $1", self.source)
        answers = await asyncio.gather(*[self.policy(n) for n in ("WS-A", "WS-B", "WS-A", "WS-B")])
        grants = [a["scan"] for a in answers if a["scan"]]
        # WS-A asking again takes its own lease over (restart), WS-B never while WS-A holds one
        owners = {await self.pool.fetchval("SELECT node_id FROM discovery_agent_scans WHERE id = $1",
                                           uuid.UUID(g["scanId"])) for g in grants}
        self.assertEqual(len(owners), 1, grants)
        live = await self.pool.fetchval("SELECT count(*) FROM discovery_agent_scans WHERE source_id = $1 "
                                        "AND status IN ('granted', 'running')", self.source)
        self.assertEqual(live, 1)

    async def test_dead_owner_lease_expires_then_fallback_takes_over(self):
        grant = (await self.policy("WS-A"))["scan"]
        await self.batch(grant, "WS-A", 1, [computer(0)], final=False)
        await self.set_online(self.a, False)
        self.assertIsNone((await self.policy("WS-B"))["scan"], "the lease is still valid")
        await self.pool.execute("UPDATE discovery_agent_state SET lease_expires_at = now() - interval '1 second' "
                                "WHERE source_id = $1", self.source)
        second = (await self.policy("WS-B"))["scan"]
        self.assertIsNotNone(second, "the expired lease is taken over at once")
        source = await self.pool.fetchrow("SELECT * FROM discovery_sources WHERE id = $1", self.source)
        self.assertIn("stopped without reporting back", source["last_error"])
        self.assertIn("WS-A", source["last_error"])
        self.assertIsNone((await self.state())["cursor_usn"], "the half scan never moved the cursor")
        with self.assertRaises(HTTPException) as late:
            await self.batch(grant, "WS-A", 2, [computer(1)], final=True)
        self.assertEqual(late.exception.status_code, 409, "the old owner's scan is no longer current")

    # ------------------------------------------------------------------------------------------- ingest auth

    async def test_only_the_scan_node_with_its_token_may_post(self):
        grant = (await self.policy("WS-A"))["scan"]
        for node, token in (("WS-B", grant["token"]), ("WS-A", "x" * 43), ("NOT-A-NODE", grant["token"])):
            with self.assertRaises(HTTPException) as denied:
                await self.batch({**grant, "token": token}, node, 1, [computer(0)])
            self.assertEqual(denied.exception.status_code, 403)
        other = await ad.create_agent_source(ad.AgentSourceCreate(
            name="other", nodeIds=[self.b], baseDns=["DC=contoso,DC=test"], enabled=True), self.pool, ADMIN)
        with self.assertRaises(HTTPException) as cross:
            await self.batch({**grant, "sourceId": other["id"]}, "WS-A", 1, [computer(0)])
        self.assertEqual(cross.exception.status_code, 403, "a scan posts only for its own source")
        self.assertEqual(len(await self.hosts()), 0)

    # ------------------------------------------------------------------------------------ batches and cursor

    async def test_resent_batch_changes_nothing(self):
        grant = (await self.policy("WS-A"))["scan"]
        objects = [computer(i) for i in range(5)]
        first = await self.batch(grant, "WS-A", 1, objects)
        self.assertEqual(first, {"acked": 1, "duplicate": False, "done": False})
        before = [dict(r) for r in await self.hosts()]
        again = await self.batch(grant, "WS-A", 1, [computer(i, usn=999) for i in range(5)])
        self.assertTrue(again["duplicate"])
        self.assertEqual([dict(r) for r in await self.hosts()], before, "rows and last_seen unchanged")
        with self.assertRaises(HTTPException) as gap:
            await self.batch(grant, "WS-A", 3, objects)
        self.assertEqual(gap.exception.status_code, 409)
        await self.batch(grant, "WS-A", 2, [], final=True)
        done = await self.batch(grant, "WS-A", 2, [], final=True)
        self.assertEqual((done["duplicate"], done["done"]), (True, True), "a resent last batch is acknowledged")

    async def test_cursor_moves_only_with_the_last_batch(self):
        grant = (await self.policy("WS-A"))["scan"]
        await self.batch(grant, "WS-A", 1, [computer(i) for i in range(500)])
        await self.batch(grant, "WS-A", 2, [computer(i) for i in range(500, 700)])
        state = await self.state()
        self.assertIsNone(state["cursor_usn"])
        await self.batch(grant, "WS-A", 3, [computer(700)], final=True, durationMs=40)
        state = await self.state()
        self.assertEqual((state["cursor_dc"], state["cursor_invocation_id"], state["cursor_usn"]),
                         (DC1["name"], DC1["invocationId"], DC1["highestCommittedUsn"]))
        self.assertEqual((state["last_objects"], state["last_batches"], state["lease_scan_id"]), (701, 3, None))
        source = await self.pool.fetchrow("SELECT * FROM discovery_sources WHERE id = $1", self.source)
        self.assertFalse(source["running"])
        self.assertIsNotNone(source["last_full_at"])

    async def test_delta_only_against_the_cursor_dc_and_invocation(self):
        await self.full_scan()
        await self.make_due()
        grant = (await self.policy("WS-A"))["scan"]
        self.assertFalse(grant["fullRequired"])
        self.assertEqual(grant["cursor"], {"dc": DC1["name"], "invocationId": DC1["invocationId"], "usn": 5000})
        for dc in (DC2, {**DC1, "invocationId": DC2["invocationId"]}):
            with self.assertRaises(HTTPException) as other:
                await self.batch(grant, "WS-A", 1, [computer(0)], full=False, dc=dc)
            self.assertEqual(other.exception.status_code, 409)
        # the agent ran a full scan instead (other DC): allowed, and the cursor follows the new DC
        await self.batch(grant, "WS-A", 1, [computer(i) for i in range(3)], final=True, full=True, dc=DC2,
                         fullReason="dc_changed")
        self.assertEqual((await self.state())["cursor_dc"], DC2["name"])

    async def test_full_scan_removes_gone_objects_delta_does_not(self):
        await self.full_scan(objects=[computer(i) for i in range(4)])
        self.assertEqual(len(await self.hosts()), 4)
        await self.make_due()
        grant = (await self.policy("WS-A"))["scan"]
        await self.batch(grant, "WS-A", 1, [computer(9, usn=5001)], final=True, full=False)
        self.assertEqual(len(await self.hosts()), 5, "a delta adds, never removes")
        await self.pool.execute("UPDATE discovery_sources SET last_full_at = now() - interval '2 days', "
                                "last_run_at = now() - interval '2 hours' WHERE id = $1", self.source)
        grant = (await self.policy("WS-A"))["scan"]
        self.assertEqual(grant["fullReason"], "daily")
        await self.batch(grant, "WS-A", 1, [computer(0), computer(1)], final=True, full=True)
        self.assertEqual([r["hostname"] for r in await self.hosts()], ["PC-00000", "PC-00001"])
        audit = await self.pool.fetchval("SELECT details FROM audit_log WHERE action = 'discovery_source.agent_scan' "
                                         "ORDER BY id DESC LIMIT 1")
        self.assertIn('"removed": 3', audit)

    async def test_empty_full_scan_removes_nothing_and_says_so(self):
        await self.full_scan(objects=[computer(i) for i in range(3)])
        await self.pool.execute("UPDATE discovery_sources SET last_full_at = NULL, scan_requested = true "
                                "WHERE id = $1", self.source)
        await self.full_scan(objects=[])
        self.assertEqual(len(await self.hosts()), 3)
        error = await self.pool.fetchval("SELECT last_error FROM discovery_sources WHERE id = $1", self.source)
        self.assertIn("nothing was removed", error)

    async def test_duplicate_guid_in_a_batch_and_node_link(self):
        await self.pool.execute("INSERT INTO nodes (node_id, hostname) VALUES ('PC-00007', 'pc-00007')")
        await self.full_scan(objects=[computer(7, usn=1), computer(7, usn=2)])
        rows = await self.hosts()
        self.assertEqual(len(rows), 1)
        self.assertIn('"usnChanged": 2', rows[0]["details"])
        self.assertEqual(await self.pool.fetchval("SELECT ad_object_guid FROM nodes WHERE node_id = 'PC-00007'"),
                         rows[0]["object_guid"])

    # ------------------------------------------------------------------------------------------------ errors

    async def test_failure_is_readable_and_releases_the_lease(self):
        await self.full_scan()
        await self.pool.execute("UPDATE discovery_sources SET scan_requested = true WHERE id = $1", self.source)
        grant = (await self.policy("WS-A"))["scan"]
        body = ad.ScanFailure(nodeId="WS-B", sourceId=grant["sourceId"], scanId=grant["scanId"], token=grant["token"],
                              kind="kerberos_failed", code="SEC_E_TIME_SKEW (0x80090324)",
                              message="The clocks on the client and server machines are skewed.", dc=DC1["name"])
        with self.assertRaises(HTTPException) as other:
            await ad.report_failure(body, self.pool, AGENT)
        self.assertEqual(other.exception.status_code, 403, "only the owner releases its lease")
        await ad.report_failure(body.model_copy(update={"nodeId": "WS-A"}), self.pool, AGENT)
        source = await self.pool.fetchrow("SELECT * FROM discovery_sources WHERE id = $1", self.source)
        self.assertEqual(source["last_error"],
                         "Kerberos authentication with the computer account failed (node WS-A, DC dc1.contoso.test): "
                         "SEC_E_TIME_SKEW (0x80090324) - The clocks on the client and server machines are skewed.")
        state = await self.state()
        self.assertEqual((state["lease_scan_id"], state["last_error_kind"], state["cursor_usn"]),
                         (None, "kerberos_failed", 5000))
        listed = (await ad.list_agent_sources(self.pool, ADMIN))["sources"][0]
        self.assertEqual((listed["errorKind"], listed["scanningNode"]), ("kerberos_failed", None))

    # ------------------------------------------------------------------------------------- admin and audit

    async def test_create_and_edit_need_domain_joined_nodes_and_are_audited(self):
        stray = await self.node("WS-WORKGROUP", joined=False)
        for ids in ([stray], [self.a, self.a], [self.a, self.b, stray]):
            with self.assertRaises((HTTPException, ValueError)):
                await ad.create_agent_source(ad.AgentSourceCreate(name="x", nodeIds=ids, baseDns=["DC=contoso,DC=test"]),
                                             self.pool, ADMIN)
        with self.assertRaises(HTTPException):
            await ad.create_agent_source(ad.AgentSourceCreate(name="x", nodeIds=[self.a], baseDns=["DC=contoso,DC=test"],
                                                              ldapFilter="(invalid"), self.pool, ADMIN)
        await self.full_scan()
        await ad.update_agent_source(self.source, ad.AgentSourceUpdate(nodeIds=[self.b, self.a],
                                                                       ldapFilter="(operatingSystem=Windows*)"),
                                     self.pool, ADMIN)
        source = await self.pool.fetchrow("SELECT * FROM discovery_sources WHERE id = $1", self.source)
        self.assertEqual((source["last_full_at"], source["scan_requested"], source["mode"], source["host"]),
                         (None, True, "agent", None))
        order = await self.pool.fetch("SELECT node_id FROM discovery_source_nodes WHERE source_id = $1 ORDER BY position",
                                      self.source)
        self.assertEqual([r["node_id"] for r in order], [self.b, self.a])
        grant = (await self.policy("WS-B"))["scan"]
        self.assertEqual(grant["fullReason"], "settings")
        actions = await self.pool.fetch("SELECT action, details FROM audit_log WHERE resource_id = $1 ORDER BY id",
                                        str(self.source))
        self.assertEqual([a["action"] for a in actions][:2], ["discovery_source.create", "discovery_source.agent_scan"])
        self.assertIn('"mode": "agent"', actions[-1]["details"])
        self.assertEqual(actions[-1]["action"], "discovery_source.update")

    async def test_ldap_worker_never_picks_an_agent_source(self):
        await self.pool.execute("UPDATE discovery_sources SET scan_requested = true WHERE id = $1", self.source)
        picked = await self.pool.fetchval("""
            SELECT id FROM discovery_sources WHERE mode = 'ldap' AND NOT running AND (scan_requested OR enabled)""")
        self.assertIsNone(picked)

    async def test_node_picker_searches_domain_joined_nodes_only(self):
        await self.node("WS-WORKGROUP", joined=False)
        for i in range(60):
            await self.node(f"LAB-{i:02d}")
        found = await ad.candidate_nodes("lab", 50, self.pool, ADMIN)
        self.assertEqual((len(found["nodes"]), found["matched"]), (50, 60))
        self.assertEqual(found["nodes"][0]["hostname"], "LAB-00")
        found = await ad.candidate_nodes("work", 20, self.pool, ADMIN)
        self.assertEqual(found["nodes"], [])
        found = await ad.candidate_nodes("ws-a", 20, self.pool, ADMIN)
        self.assertEqual([(n["hostname"], n["domain"], n["online"]) for n in found["nodes"]],
                         [("WS-A", "contoso.test", True)])

    async def test_deleting_a_source_or_node_cascades(self):
        await self.full_scan()
        await self.pool.execute("DELETE FROM nodes WHERE id = $1", self.b)
        self.assertEqual(await self.pool.fetchval("SELECT count(*) FROM discovery_source_nodes WHERE source_id = $1",
                                                  self.source), 1)
        await agentless_discovery.delete_source(self.source, self.pool, ADMIN)
        for table in ("discovery_agent_state", "discovery_agent_scans", "discovery_source_nodes"):
            self.assertEqual(await self.pool.fetchval(f"SELECT count(*) FROM {table}"), 0, table)


V0_12_1_SOURCE = """
    INSERT INTO discovery_credentials (id, name, kind, username, secret)
        VALUES ('00000000-0000-0000-0000-0000000000c1', 'reader', 'ad', 'reader@contoso.test', '\\x00');
    INSERT INTO discovery_sources (id, name, host, port, credential_id, base_dns, enabled, usn_cursor, last_full_at)
        VALUES ('00000000-0000-0000-0000-0000000000a1', 'ldaps', 'dc1.contoso.test', 636,
                '00000000-0000-0000-0000-0000000000c1', ARRAY['DC=contoso,DC=test'], true, 4242, now());
    INSERT INTO discovery_hosts (identity_key, source, source_id, object_guid, hostname)
        VALUES ('ad:g1', 'ad', '00000000-0000-0000-0000-0000000000a1', 'g1', 'PC-1');
"""


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class UpgradeFromV0121(Db):
    async def test_existing_ldaps_source_keeps_its_mode_and_data(self):
        # v0.12.1's discovery tables are agentless_discovery.ensure_schema as of v0.12.1 (unchanged since)
        await agentless_discovery.ensure_schema(self.pool)
        await self.pool.execute(V0_12_1_SOURCE)
        before = dict(await self.pool.fetchrow("SELECT * FROM discovery_sources"))
        await ad.ensure_schema(self.pool)
        await ad.ensure_schema(self.pool)
        after = dict(await self.pool.fetchrow("SELECT * FROM discovery_sources"))
        self.assertEqual(after.pop("mode"), "ldap")
        self.assertEqual(after, before)
        self.assertEqual(await self.pool.fetchval("SELECT count(*) FROM discovery_hosts"), 1)
        with self.assertRaises(asyncpg.CheckViolationError):
            await self.pool.execute("UPDATE discovery_sources SET host = NULL")
        with self.assertRaises(asyncpg.CheckViolationError):
            await self.pool.execute("UPDATE discovery_sources SET mode = 'other'")


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class UpgradeFromV081(Db):
    schema = "v0.8.1"

    async def test_first_start_creates_everything_and_agent_mode_works(self):
        await self.start()
        node = await self.node("WS-A")
        created = await ad.create_agent_source(ad.AgentSourceCreate(
            name="contoso", nodeIds=[node], baseDns=["DC=contoso,DC=test"], enabled=True), self.pool, ADMIN)
        grant = (await ad.agent_policy("WS-A", self.pool, AGENT))["scan"]
        self.assertEqual(grant["sourceId"], created["id"])
        body = ad.Batch(nodeId="WS-A", sourceId=grant["sourceId"], scanId=grant["scanId"], token=grant["token"],
                        seq=1, final=True, full=True, dc=DC1, objects=[computer(1)])
        await ad.ingest_batch(body, self.pool, AGENT)
        self.assertEqual(await self.pool.fetchval("SELECT count(*) FROM discovery_hosts"), 1)
