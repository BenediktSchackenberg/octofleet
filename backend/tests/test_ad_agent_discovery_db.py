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
import agent_wait
import agentless_discovery
import discovery_classify
from auth import CurrentUser

BACKEND = Path(__file__).parents[1]
AGENT = CurrentUser("system", "system", ["inventory:write"])
ADMIN = CurrentUser(str(uuid.uuid4()), "test-admin", ["discovery:manage", "discovery:read"])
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
        for _ in range(2):  # startup runs it on every start, in this order (main.lifespan)
            await agentless_discovery.ensure_schema(self.pool)
            await ad.ensure_schema(self.pool)
            await discovery_classify.ensure_schema(self.pool)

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
        # the node of that computer (same name in the same DNS domain) gets its objectGUID; a node with the same short
        # name in another domain does not (agentless_discovery.save_ad_records: a short name is not unique)
        for node_id, domain in (("PC-00007", "contoso.test"), ("PC-00007-OTHER", "fabrikam.test")):
            row = await self.pool.fetchval("INSERT INTO nodes (node_id, hostname) VALUES ($1, 'pc-00007') RETURNING id",
                                           node_id)
            await self.pool.execute("INSERT INTO system_current (node_id, domain) VALUES ($1, $2)", row, domain)
        await self.full_scan(objects=[computer(7, usn=1), computer(7, usn=2)])
        rows = await self.hosts()
        self.assertEqual(len(rows), 1)
        self.assertIn('"usnChanged": 2', rows[0]["details"])
        self.assertEqual(await self.pool.fetchval("SELECT ad_object_guid FROM nodes WHERE node_id = 'PC-00007'"),
                         rows[0]["object_guid"])
        self.assertIsNone(await self.pool.fetchval("SELECT ad_object_guid FROM nodes WHERE node_id = 'PC-00007-OTHER'"))

    async def test_rows_keep_what_other_steps_added_and_are_classified_again(self):
        # as an LDAPS scan: the DNS lookup's result in details stays, the row is classified again (class_version)
        await self.full_scan()
        await self.pool.execute("""UPDATE discovery_hosts SET details = details || '{"dns": {"status": "ok"}}',
                                   class_version = 3 WHERE source_id = $1""", self.source)
        await self.make_due()
        await self.full_scan(objects=[computer(i, usn=200) for i in range(3)])
        for row in await self.hosts():
            self.assertIn('"dns": {"status": "ok"}', row["details"])
            self.assertIn('"usnChanged": 200', row["details"])
            self.assertIsNone(row["class_version"])
            self.assertFalse(row["disabled"])

    async def test_ldaps_worker_and_stuck_scan_release_leave_agent_sources_alone(self):
        # an agent scan holds running = true for its lease; the LDAPS side never picks it up or ends it
        await self.pool.execute("UPDATE discovery_sources SET running = true, scan_requested = true, "
                                "running_started_at = now() - interval '5 hours' WHERE id = $1", self.source)
        async with self.pool.acquire() as conn:
            self.assertEqual(await agentless_discovery.release_stuck_scans(conn), [])
        source = await self.pool.fetchrow("SELECT running, last_error FROM discovery_sources WHERE id = $1", self.source)
        self.assertEqual((source["running"], source["last_error"]), (True, None))

    async def test_ldaps_routes_on_an_agent_source(self):
        # listed with its mode (the UI shows it in the agent card only); the LDAPS fields cannot be set on it;
        # enable/disable, base DNs and Scan now through the shared source routes still work
        listed = (await agentless_discovery.list_sources(self.pool, ADMIN))["sources"]
        self.assertEqual([(s["id"], s["mode"]) for s in listed], [(str(self.source), "agent")])
        for field, value in (("host", "dc1.contoso.test"), ("domain", "contoso.test"), ("port", 636),
                             ("credentialId", uuid.uuid4())):
            with self.assertRaises(HTTPException) as refused:
                await agentless_discovery.update_source(
                    self.source, agentless_discovery.SourceUpdate(**{field: value}), self.pool, ADMIN)
            self.assertEqual(refused.exception.status_code, 400, field)
        await agentless_discovery.update_source(self.source, agentless_discovery.SourceUpdate(enabled=False),
                                                self.pool, ADMIN)
        await agentless_discovery.request_scan(self.source, self.pool, ADMIN)
        source = await self.pool.fetchrow("SELECT * FROM discovery_sources WHERE id = $1", self.source)
        self.assertEqual((source["enabled"], source["scan_requested"], source["host"], source["domain"], source["mode"]),
                         (False, True, None, None, "agent"))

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


    # ------------------------------------------------------------------- failover after a failure (round 2)

    async def fail(self, grant, node, kind, code=None, scope=None, message="failed"):
        body = ad.ScanFailure(nodeId=node, sourceId=grant["sourceId"], scanId=grant["scanId"], token=grant["token"],
                              kind=kind, code=code, message=message, dc=DC1["name"], scope=scope)
        return await ad.report_failure(body, self.pool, AGENT)

    async def scan_now(self):
        await self.pool.execute("UPDATE discovery_sources SET scan_requested = true WHERE id = $1", self.source)

    async def retry_now(self):
        await self.pool.execute("UPDATE discovery_agent_state SET retry_at = now() - interval '1 second' "
                                "WHERE source_id = $1", self.source)

    async def test_node_local_failure_goes_to_the_fallback_after_the_retry_delay(self):
        await self.full_scan("WS-A")
        await self.scan_now()
        grant = (await self.policy("WS-A"))["scan"]
        answer = await self.fail(grant, "WS-A", "kerberos_failed", "SEC_E_TIME_SKEW (0x80090324)", scope="node",
                                 message="The clocks on the client and server machines are skewed.")
        self.assertTrue(answer["failover"])
        state = await self.state()
        self.assertEqual((state["failover_node_id"], state["failover_from_node_id"]), (self.b, self.a))
        delay = (state["retry_at"] - state["failover_at"]).total_seconds()
        self.assertAlmostEqual(delay, ad.RETRY_AFTER_NODE_FAILURE_SECONDS, delta=2)
        # within the retry delay nobody scans, both nodes online
        self.assertIsNone((await self.policy("WS-B"))["scan"])
        self.assertIsNone((await self.policy("WS-A"))["scan"])
        await self.retry_now()
        self.assertIsNone((await self.policy("WS-A"))["scan"], "the failed first node does not take it back")
        fallback = (await self.policy("WS-B"))["scan"]
        self.assertEqual((fallback["fullRequired"], fallback["fullReason"]), (True, "failover"))
        listed = (await ad.list_agent_sources(self.pool, ADMIN))["sources"][0]
        self.assertEqual(listed["scanningNode"], "WS-B")
        self.assertEqual((listed["failover"]["node"], listed["failover"]["from"], listed["failover"]["reason"]),
                         ("WS-B", "WS-A", "Kerberos authentication with the computer account failed: "
                                          "SEC_E_TIME_SKEW (0x80090324)"))
        await self.batch(fallback, "WS-B", 1, [computer(i) for i in range(3)], final=True, full=True)
        self.assertIsNone((await self.pool.fetchrow("SELECT last_error FROM discovery_sources WHERE id = $1",
                                                    self.source))["last_error"])
        # inside the interval (a Scan now): still the fallback, no flapping
        await self.scan_now()
        self.assertIsNone((await self.policy("WS-A"))["scan"])
        again = (await self.policy("WS-B"))["scan"]
        self.assertIsNotNone(again)
        await self.batch(again, "WS-B", 1, [computer(0)], final=True, full=True)
        # the next interval: the first node first again (full - the cursor is the fallback's)
        await self.pool.execute("UPDATE discovery_agent_state SET failover_at = now() - interval '61 minutes' "
                                "WHERE source_id = $1", self.source)
        await self.make_due()
        self.assertIsNone((await self.policy("WS-B"))["scan"])
        back = (await self.policy("WS-A"))["scan"]
        self.assertEqual(back["fullReason"], "failover")
        self.assertIsNone((await self.state())["failover_node_id"])
        self.assertIsNone((await ad.list_agent_sources(self.pool, ADMIN))["sources"][0]["failover"])
        # it fails node-locally again: the fallback again
        await self.fail(back, "WS-A", "dc_unreachable", "LDAP 0x51 LDAP_SERVER_DOWN", scope="node")
        self.assertEqual((await self.state())["failover_node_id"], self.b)

    async def test_fallback_failing_too_does_not_flip_back_inside_the_interval(self):
        await self.scan_now()
        grant = (await self.policy("WS-A"))["scan"]
        await self.fail(grant, "WS-A", "time_limit", scope="node")
        await self.retry_now()
        fallback = (await self.policy("WS-B"))["scan"]
        await self.fail(fallback, "WS-B", "kerberos_failed", scope="node")
        state = await self.state()
        self.assertEqual((state["failover_node_id"], state["retry_at"]), (self.b, None), "no retry, no flip")
        self.assertIsNone((await self.policy("WS-A"))["scan"])
        self.assertIsNone((await self.policy("WS-B"))["scan"], "not due: no automatic retry loop")

    async def test_domain_wide_failure_never_fails_over(self):
        for scope, kind, code in ((None, "ldap_error", "LDAP 32 noSuchObject"), ("domain", "ldap_error", "LDAP 0x57 LDAP_FILTER_ERROR"),
                                  ("domain", "ldap_error", "LDAP 50 insufficientAccessRights"), (None, "size_limit", "LDAP 4 sizeLimitExceeded")):
            await self.scan_now()
            grant = (await self.policy("WS-A"))["scan"]
            answer = await self.fail(grant, "WS-A", kind, code, scope=scope, message="refused")
            self.assertFalse(answer["failover"], code)
            state = await self.state()
            self.assertEqual((state["failover_node_id"], state["retry_at"]), (None, None), code)
            self.assertIsNone((await self.policy("WS-B"))["scan"], code)
            error = await self.pool.fetchval("SELECT last_error FROM discovery_sources WHERE id = $1", self.source)
            self.assertIn(code, error)
        # the agent's classification wins over the kind: an ldap_error it calls node-local fails over
        await self.scan_now()
        grant = (await self.policy("WS-A"))["scan"]
        self.assertTrue((await self.fail(grant, "WS-A", "ldap_error", "LDAP 1 operationsError", scope="node"))["failover"])

    async def test_no_failover_to_an_offline_fallback(self):
        await self.set_online(self.b, False)
        await self.scan_now()
        grant = (await self.policy("WS-A"))["scan"]
        self.assertFalse((await self.fail(grant, "WS-A", "kerberos_failed", scope="node"))["failover"])
        self.assertIsNone((await self.state())["failover_node_id"])

    async def test_crashed_first_node_fails_over_at_once(self):
        grant = (await self.policy("WS-A"))["scan"]
        await self.batch(grant, "WS-A", 1, [computer(0)])
        await self.pool.execute("UPDATE discovery_agent_state SET lease_expires_at = now() - interval '1 second' "
                                "WHERE source_id = $1", self.source)
        self.assertIsNone((await self.policy("WS-A"))["scan"], "the crashed node is not given it again")
        taken = (await self.policy("WS-B"))["scan"]
        self.assertEqual(taken["fullReason"], "first")
        state = await self.state()
        self.assertEqual((state["failover_node_id"], state["last_error_code"]), (self.b, "lease_expired"))

    # ------------------------------------------------------------------------------------- preview (round 2)

    def preview_body(self, nodes=None, **kw):
        return ad.AgentPreviewRequest(**{"nodeIds": nodes or [self.a, self.b],
                                         "baseDns": ["OU=Workstations,DC=contoso,DC=test"],
                                         "ldapFilter": "(operatingSystem=Windows*)", **kw})

    async def answer(self, preview, node, **kw):
        body = ad.PreviewResult(nodeId=node, previewId=preview["previewId"], token=preview["token"], **kw)
        return await ad.preview_result(body, self.pool, AGENT)

    async def previews(self):
        return await self.pool.fetchval("SELECT count(*) FROM discovery_agent_previews")

    async def test_preview_lifecycle_rows_deleted_after_the_read(self):
        asked = await ad.request_preview(self.preview_body(), self.pool, ADMIN)
        self.assertEqual((asked["node"], asked["pollSeconds"], asked["expiresInSeconds"]), ("WS-A", 60, 120))
        # the long-poll wakes the node at once
        woken = await agent_wait.hub.wait(["WS-A"], {ad.WAKE_KIND}, 0.2)
        self.assertEqual(woken, [ad.WAKE_KIND])
        self.assertNotIn("preview", await self.policy("WS-B"), "only the first online chosen node")
        policy = await self.policy("WS-A")
        preview = policy["preview"]
        self.assertIsNone(policy["scan"], "one thing at a time")
        self.assertEqual((preview["baseDns"], preview["ldapFilter"], preview["maxRows"], preview["searchScope"]),
                         (["OU=Workstations,DC=contoso,DC=test"], "(operatingSystem=Windows*)", 50, "subtree"))
        self.assertTrue(10 <= preview["timeLimitSeconds"] <= ad.PREVIEW_TIME_LIMIT_SECONDS)
        self.assertNotIn("preview", await self.policy("WS-A"), "given once")
        running = await ad.read_preview(uuid.UUID(asked["id"]), self.pool, ADMIN)
        self.assertEqual((running["status"], running["node"]), ("running", "WS-A"))
        for node, token in (("WS-B", preview["token"]), ("WS-A", "y" * 43)):
            with self.assertRaises(HTTPException) as denied:
                await self.answer({**preview, "token": token}, node, count=1)
            self.assertEqual(denied.exception.status_code, 403)
        rows = [{"name": f"PC-{i}", "dnsHostName": f"pc-{i}.contoso.test", "operatingSystem": "Windows 11",
                 "distinguishedName": f"CN=PC-{i},OU=Workstations,DC=contoso,DC=test"} for i in range(50)]
        await self.answer(preview, "WS-A", count=1234, countComplete=True, rows=rows, dc=DC1["name"])
        stored = await self.pool.fetchval("SELECT result::text FROM discovery_agent_previews")
        self.assertIn("PC-49", stored)
        done = await ad.read_preview(uuid.UUID(asked["id"]), self.pool, ADMIN)
        self.assertEqual((done["status"], done["count"], done["dc"], done["node"], len(done["rows"])),
                         ("done", 1234, DC1["name"], "WS-A", 50))
        self.assertEqual(await self.previews(), 0, "the rows are gone after the read")
        with self.assertRaises(HTTPException) as gone:
            await ad.read_preview(uuid.UUID(asked["id"]), self.pool, ADMIN)
        self.assertEqual(gone.exception.status_code, 404)
        audit = await self.pool.fetch("SELECT action, details FROM audit_log WHERE action LIKE 'discovery_source.preview%' "
                                      "ORDER BY id")
        self.assertEqual([a["action"] for a in audit], ["discovery_source.preview", "discovery_source.preview_result"])
        self.assertIn('"count": 1234', audit[1]["details"])
        self.assertNotIn("PC-", "".join(a["details"] for a in audit), "no object names in the audit")
        persistence = await self.pool.fetchval("SELECT relpersistence::text FROM pg_class "
                                              "WHERE relname = 'discovery_agent_previews'")
        self.assertEqual(persistence, "u", "UNLOGGED: never in the WAL or a replica")
        with self.assertRaises(ValueError):
            ad.PreviewResult(nodeId="WS-A", previewId=uuid.uuid4(), token="z" * 43, rows=rows + rows[:1])

    async def test_one_open_preview_per_source_and_user(self):
        first = await ad.request_preview(self.preview_body(), self.pool, ADMIN)
        second = await ad.request_preview(self.preview_body(), self.pool, ADMIN)
        self.assertEqual(await self.previews(), 1, "a new preview replaces the open one")
        with self.assertRaises(HTTPException):
            await ad.read_preview(uuid.UUID(first["id"]), self.pool, ADMIN)
        await ad.request_preview(self.preview_body(sourceId=self.source), self.pool, ADMIN)
        other = CurrentUser(str(uuid.uuid4()), "other-admin", ["discovery:manage"])
        await self.pool.execute("INSERT INTO users (id, username, password_hash) VALUES ($1, 'other-admin', 'x')",
                                uuid.UUID(other.id))
        await ad.request_preview(self.preview_body(), self.pool, other)
        self.assertEqual(await self.previews(), 3, "per source (or new source) and per admin")
        with self.assertRaises(HTTPException) as foreign:
            await ad.read_preview(uuid.UUID(second["id"]), self.pool, other)
        self.assertEqual(foreign.exception.status_code, 404, "only the admin who asked reads it")

    async def test_preview_expires_and_late_answers_are_refused(self):
        asked = await ad.request_preview(self.preview_body(), self.pool, ADMIN)
        preview = (await self.policy("WS-A"))["preview"]
        await self.pool.execute("UPDATE discovery_agent_previews SET expires_at = now() - interval '1 second'")
        with self.assertRaises(HTTPException) as late:
            await self.answer(preview, "WS-A", count=3)
        self.assertEqual(late.exception.status_code, 410)
        expired = await ad.read_preview(uuid.UUID(asked["id"]), self.pool, ADMIN)
        self.assertEqual((expired["status"], expired["node"], expired["running"]), ("expired", "WS-A", True))
        self.assertEqual(await self.previews(), 0)
        # an unread one (answered or not) is swept a minute after its expiry by the next poll of any node
        await ad.request_preview(self.preview_body(sourceId=self.source), self.pool, ADMIN)
        answered = (await self.policy("WS-A"))["preview"]
        await self.answer(answered, "WS-A", count=2, rows=[{"name": "PC-1"}, {"name": "PC-2"}])
        await ad.request_preview(self.preview_body(), self.pool, ADMIN)
        await self.pool.execute("UPDATE discovery_agent_previews SET expires_at = now() - interval '59 seconds'")
        await self.policy("WS-B")
        self.assertEqual(await self.previews(), 2, "kept for a minute after expiry")
        await self.pool.execute("UPDATE discovery_agent_previews SET expires_at = now() - interval '61 seconds'")
        await self.policy("WS-B")
        self.assertEqual(await self.previews(), 0)

    async def test_scan_now_save_and_enable_wake_the_nodes(self):
        """Scan now, saving, editing and enabling an agent source wake its nodes (the live test waited for the 15-minute
        poll); a disabled source and an LDAPS source wake nobody."""
        self.assertEqual(agentless_discovery.AD_AGENT_WAKE_KIND, ad.WAKE_KIND)
        woken = []
        original = agent_wait.notify
        agent_wait.notify = lambda keys, kind: woken.append((tuple(keys)[2], kind))
        try:
            await agentless_discovery.request_scan(self.source, self.pool, ADMIN)
            self.assertEqual(sorted(woken), [("WS-A", ad.WAKE_KIND), ("WS-B", ad.WAKE_KIND)])
            woken.clear()
            await ad.update_agent_source(self.source, ad.AgentSourceUpdate(name="renamed"), self.pool, ADMIN)
            self.assertEqual(len(woken), 2)
            woken.clear()
            await self.pool.execute("UPDATE discovery_sources SET enabled = false WHERE id = $1", self.source)
            await agentless_discovery.request_scan(self.source, self.pool, ADMIN)
            self.assertEqual(woken, [], "a disabled source wakes nobody")
            await agentless_discovery.update_source(self.source, agentless_discovery.SourceUpdate(enabled=True),
                                                    self.pool, ADMIN)
            self.assertEqual(len(woken), 2, "enabling wakes its nodes")
            woken.clear()
            created = await ad.create_agent_source(ad.AgentSourceCreate(
                name="new", nodeIds=[self.b], baseDns=["DC=contoso,DC=test"], enabled=True), self.pool, ADMIN)
            self.assertEqual(woken, [("WS-B", ad.WAKE_KIND)])
            woken.clear()
            ldaps = await self.pool.fetchval("""
                INSERT INTO discovery_sources (name, mode, host, port, base_dns, enabled)
                VALUES ('ldaps', 'ldap', 'dc1.contoso.test', 636, ARRAY['DC=contoso,DC=test'], true) RETURNING id""")
            await agentless_discovery.request_scan(ldaps, self.pool, ADMIN)
            self.assertEqual(woken, [], "an LDAPS source has no nodes to wake")
            self.assertTrue(created["id"])
        finally:
            agent_wait.notify = original

    async def test_preview_goes_to_the_first_online_node_even_unassigned(self):
        await self.set_online(self.a, False)
        asked = await ad.request_preview(self.preview_body(), self.pool, ADMIN)
        self.assertEqual(asked["node"], "WS-B")
        self.assertIn("preview", await self.policy("WS-B"))
        lone = await self.node("WS-C")
        asked = await ad.request_preview(self.preview_body(nodes=[lone]), self.pool, ADMIN)
        self.assertEqual((asked["node"], asked["pollSeconds"]), ("WS-C", ad.POLL_IDLE_SECONDS))
        policy = await self.policy("WS-C")
        self.assertTrue(policy["enabled"])
        self.assertIsNone(policy["scan"])
        self.assertEqual(policy["preview"]["baseDns"], ["OU=Workstations,DC=contoso,DC=test"])
        await self.set_online(self.b, False)
        await self.set_online(lone, False)
        with self.assertRaises(HTTPException) as offline:
            await ad.request_preview(self.preview_body(nodes=[self.b, lone]), self.pool, ADMIN)
        self.assertEqual(offline.exception.status_code, 409)
        self.assertIn("WS-B, WS-C", offline.exception.detail)

    async def test_preview_error_is_readable_and_checked_like_a_source(self):
        with self.assertRaises(HTTPException):
            await ad.request_preview(self.preview_body(ldapFilter="(invalid"), self.pool, ADMIN)
        with self.assertRaises(HTTPException):
            await ad.request_preview(self.preview_body(nodes=[await self.node("WS-WG", joined=False)]), self.pool, ADMIN)
        asked = await ad.request_preview(self.preview_body(), self.pool, ADMIN)
        preview = (await self.policy("WS-A"))["preview"]
        await self.answer(preview, "WS-A", error={"kind": "ldap_error", "code": "LDAP 32 noSuchObject",
                                                  "message": "The object does not exist.", "dc": DC1["name"]})
        failed = await ad.read_preview(uuid.UUID(asked["id"]), self.pool, ADMIN)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error"], "The domain controller refused the query (node WS-A, DC dc1.contoso.test): "
                                          "LDAP 32 noSuchObject - The object does not exist.")
        self.assertEqual(await self.previews(), 0)

    # ------------------------------------------------------------------- deleting a source (round 2, item 3)

    async def test_delete_removes_only_what_this_source_found(self):
        await self.full_scan("WS-A", objects=[computer(i) for i in range(4)])
        other = await ad.create_agent_source(ad.AgentSourceCreate(
            name="servers", nodeIds=[self.b], baseDns=["DC=contoso,DC=test"], enabled=True), self.pool, ADMIN)
        grant = (await self.policy("WS-B"))["scan"]
        self.assertEqual(grant["sourceId"], other["id"])
        await self.batch(grant, "WS-B", 1, [computer(2), computer(3)], final=True, full=True)
        # another method knows PC-00001 (a neighbor or probe entry with the same host name)
        await self.pool.execute("INSERT INTO discovery_hosts (identity_key, source, hostname, ip) "
                                "VALUES ('probe:10.0.0.1', 'probe', 'pc-00001', '10.0.0.1')")
        impact = await agentless_discovery.source_delete_impact(self.source, self.pool, ADMIN)
        self.assertEqual(impact, {"remove": 1, "keep": 3})
        answer = await agentless_discovery.delete_source(self.source, self.pool, ADMIN)
        self.assertEqual((answer["removed"], answer["kept"]), (1, 3))
        rows = {r["hostname"]: r for r in await self.pool.fetch("SELECT * FROM discovery_hosts WHERE source = 'ad'")}
        self.assertEqual(sorted(rows), ["PC-00001", "PC-00002", "PC-00003"])
        self.assertEqual((rows["PC-00001"]["source_id"], rows["PC-00001"]["source_ids"]), (None, []))
        self.assertEqual((str(rows["PC-00002"]["source_id"]), [str(x) for x in rows["PC-00002"]["source_ids"]]),
                         (other["id"], [other["id"]]))
        audit = await self.pool.fetchval("SELECT details FROM audit_log WHERE action = 'discovery_source.delete'")
        self.assertIn('"removed": 1', audit)
        self.assertIn('"kept": 3', audit)
        self.assertNotIn("PC-", audit, "counts only, no names")
        # the other source's own entries all go with it now
        self.assertEqual(await agentless_discovery.source_delete_impact(uuid.UUID(other["id"]), self.pool, ADMIN),
                         {"remove": 2, "keep": 0})

    async def test_delete_an_ldaps_source_the_same_way(self):
        ldaps = await self.pool.fetchval("""
            INSERT INTO discovery_sources (name, mode, host, base_dns) VALUES ('ldaps', 'ldap', 'dc1.contoso.test',
                ARRAY['DC=contoso,DC=test']) RETURNING id""")
        await self.full_scan("WS-A", objects=[computer(0)])
        await self.pool.execute("""
            INSERT INTO discovery_hosts (identity_key, source, source_id, source_ids, object_guid, hostname) VALUES
                ('ad:l1', 'ad', $1, ARRAY[$1]::uuid[], 'l1', 'SRV-1'),
                ('ad:' || $2, 'ad', $1, ARRAY[$3::uuid, $1]::uuid[], $2, 'PC-00000')
             ON CONFLICT (identity_key) DO UPDATE SET source_id = EXCLUDED.source_id, source_ids = EXCLUDED.source_ids
        """, ldaps, computer(0)["guid"], self.source)
        self.assertEqual(await agentless_discovery.source_delete_impact(ldaps, self.pool, ADMIN), {"remove": 1, "keep": 1})
        await agentless_discovery.delete_source(ldaps, self.pool, ADMIN)
        rows = await self.pool.fetch("SELECT hostname, source_id FROM discovery_hosts WHERE source = 'ad'")
        self.assertEqual([(r["hostname"], r["source_id"]) for r in rows], [("PC-00000", self.source)])
        with self.assertRaises(HTTPException) as missing:
            await agentless_discovery.source_delete_impact(ldaps, self.pool, ADMIN)
        self.assertEqual(missing.exception.status_code, 404)

    async def test_full_scan_unlinks_what_another_source_still_has(self):
        await self.full_scan("WS-A", objects=[computer(0), computer(1)])
        other = await ad.create_agent_source(ad.AgentSourceCreate(
            name="servers", nodeIds=[self.b], baseDns=["DC=contoso,DC=test"], enabled=True), self.pool, ADMIN)
        grant = (await self.policy("WS-B"))["scan"]
        await self.batch(grant, "WS-B", 1, [computer(1)], final=True, full=True)
        await self.pool.execute("UPDATE discovery_hosts SET source_id = $1, last_seen = now() - interval '1 hour'",
                                self.source)
        await self.pool.execute("UPDATE discovery_sources SET last_full_at = NULL, scan_requested = true WHERE id = $1",
                                self.source)
        await self.full_scan("WS-A", objects=[computer(5)])
        rows = {r["hostname"]: r for r in await self.pool.fetch("SELECT * FROM discovery_hosts")}
        self.assertNotIn("PC-00000", rows, "only this source had it: removed")
        self.assertEqual(([str(x) for x in rows["PC-00001"]["source_ids"]], str(rows["PC-00001"]["source_id"])),
                         ([other["id"]], other["id"]), "the other source still has it: only the link goes")


EXISTING_SOURCES = """
    INSERT INTO discovery_credentials (id, name, kind, username, secret)
        VALUES ('00000000-0000-0000-0000-0000000000c1', 'reader', 'ad', 'reader@contoso.test', '\\x00');
    -- v0.12.1: a source pins its DC (host)
    INSERT INTO discovery_sources (id, name, host, port, credential_id, base_dns, enabled, usn_cursor, last_full_at)
        VALUES ('00000000-0000-0000-0000-0000000000a1', 'ldaps', 'dc1.contoso.test', 636,
                '00000000-0000-0000-0000-0000000000c1', ARRAY['DC=contoso,DC=test'], true, 4242, now());
    -- later: a source names its domain only (DCs from DNS SRV), host NULL - as on a live server
    INSERT INTO discovery_sources (id, name, host, domain, port, credential_id, base_dns, enabled, usn_cursor, usn_dc,
                                   last_full_at)
        VALUES ('00000000-0000-0000-0000-0000000000a2', 'by domain', NULL, 'fabrikam.test', 636,
                '00000000-0000-0000-0000-0000000000c1', ARRAY['DC=fabrikam,DC=test'], true, 777, 'dc2.fabrikam.test',
                now());
    INSERT INTO discovery_hosts (identity_key, source, source_id, object_guid, hostname)
        VALUES ('ad:g1', 'ad', '00000000-0000-0000-0000-0000000000a1', 'g1', 'PC-1'),
               ('ad:g2', 'ad', '00000000-0000-0000-0000-0000000000a2', 'g2', 'PC-2');
"""


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class UpgradeExistingLdapsSources(Db):
    async def test_existing_ldaps_sources_keep_their_mode_target_and_cursor(self):
        # the discovery tables of a server before the agent mode: this branch's agentless schema without `mode`
        await agentless_discovery.ensure_schema(self.pool)
        await self.pool.execute("ALTER TABLE discovery_sources DROP COLUMN mode")
        await self.pool.execute("ALTER TABLE discovery_hosts DROP COLUMN source_ids")  # added with the agent mode
        await self.pool.execute(EXISTING_SOURCES)
        before = [dict(r) for r in await self.pool.fetch("SELECT * FROM discovery_sources ORDER BY id")]
        for _ in range(2):  # the upgrade start, then a second start: a no-op
            await agentless_discovery.ensure_schema(self.pool)
            await ad.ensure_schema(self.pool)
        after = [dict(r) for r in await self.pool.fetch("SELECT * FROM discovery_sources ORDER BY id")]
        self.assertEqual([row.pop("mode") for row in after], ["ldap", "ldap"])
        self.assertEqual(after, before)
        self.assertEqual(await self.pool.fetchval("SELECT count(*) FROM discovery_hosts"), 2)
        self.assertEqual([r["source_ids"] for r in await self.pool.fetch(
            "SELECT source_ids::text FROM discovery_hosts ORDER BY identity_key")],
            ["{00000000-0000-0000-0000-0000000000a1}", "{00000000-0000-0000-0000-0000000000a2}"],
            "filled from source_id once")
        # an LDAPS source needs its domain or a pinned DC; only an agent source has neither
        with self.assertRaises(asyncpg.CheckViolationError):
            await self.pool.execute("UPDATE discovery_sources SET host = NULL "
                                    "WHERE id = '00000000-0000-0000-0000-0000000000a1'")
        with self.assertRaises(asyncpg.CheckViolationError):
            await self.pool.execute("UPDATE discovery_sources SET domain = NULL "
                                    "WHERE id = '00000000-0000-0000-0000-0000000000a2'")
        with self.assertRaises(asyncpg.CheckViolationError):
            await self.pool.execute("UPDATE discovery_sources SET mode = 'other'")
        await self.pool.execute("UPDATE discovery_sources SET mode = 'agent', host = NULL, domain = NULL "
                                "WHERE id = '00000000-0000-0000-0000-0000000000a2'")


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
