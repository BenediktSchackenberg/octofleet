"""Agent removed on the device (its uninstall's goodbye) and lost agents (silent, but the device is on the network),
on a real TimescaleDB. TEST_DATABASE_URL must permit CREATE DATABASE."""
import json
import os
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import asyncpg
from fastapi import HTTPException

import agent_presence
import agentless_discovery
import alert_notify
import client_push
import discovered
import discovery_classify
import discovery_status
import node_removal
import node_status
import os_eol
import oui
import push_keys
import push_trust
from auth import CurrentUser


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class Presence(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "presence_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=4)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
            await node_removal.ensure_schema(conn)
        for module in (discovery_status, oui, os_eol, agentless_discovery, client_push, push_keys, push_trust, discovered, discovery_classify,
                       agent_presence):
            await module.ensure_schema(self.pool)
        self.user = CurrentUser(id=None, username="admin", permissions=["*"], is_superuser=True)
        self.events = []

        async def trigger(_pool, event, data):
            self.events.append((event, data))
        patch = mock.patch.object(alert_notify, "trigger_alert", trigger)
        patch.start()
        self.addCleanup(patch.stop)
        agent_presence._next_check = datetime.min.replace(tzinfo=timezone.utc)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def node(self, name, mac, ip, last_seen="now()"):
        async with self.pool.acquire() as conn:
            node = await conn.fetchval(f"""INSERT INTO nodes (node_id, hostname, last_seen) VALUES ($1, $1, {last_seen})
                                           RETURNING id""", name)
            await conn.execute("""INSERT INTO network_current (node_id, adapters) VALUES ($1, $2::jsonb)""", node,
                               '[{"macAddress": "%s", "ipv4Addresses": [{"address": "%s"}]}]' % (mac, ip))
        return node

    async def seen(self, source, mac, ip, last_seen="now()", ptr=None):
        async with self.pool.acquire() as conn:
            return await conn.fetchval(f"""
                INSERT INTO discovery_hosts (identity_key, source, mac, ip, last_seen, details)
                VALUES ($1, $2, $3, $4, {last_seen}, $5::jsonb) RETURNING id""",
                f"{source}:{mac or ip}", source, mac, ip, '{"ptr": {"name": "%s"}}' % ptr if ptr else "{}")

    async def listing(self):
        return await discovered.list_discovered(source=None, os_name=None, ou=None, search=None, kind=None,
                                                include_ignored=False, include_stale=False, limit=200, offset=0,
                                                db=self.pool, _user=None)

    async def test_goodbye_marks_the_node_once_and_only_its_own(self):
        node = await self.node("srv-11", "02:A7:00:00:00:11", "10.0.0.11")
        other = await self.node("srv-12", "02:A7:00:00:00:12", "10.0.0.12")
        await self.seen("neighbor", "02a700000011", "10.0.0.11")
        self.assertEqual((await self.listing())["total"], 0)  # the device has an agent
        secret = (await agent_presence.claim_goodbye_secret("srv-11", self.pool))["secret"]
        other_secret = (await agent_presence.claim_goodbye_secret("srv-12", self.pool))["secret"]
        with self.assertRaises(HTTPException) as again:
            await agent_presence.claim_goodbye_secret("srv-11", self.pool)
        self.assertEqual(again.exception.status_code, 409)  # handed out once
        for wrong in (None, "x", other_secret):  # none, a guess, another node's secret
            with self.assertRaises(HTTPException) as refused:
                await agent_presence.agent_removed("srv-11", self.pool, wrong)
            self.assertEqual(refused.exception.status_code, 403)

        await agent_presence.agent_removed("srv-11", self.pool, secret)
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT removal_state, agent_removed_at, goodbye_secret_hash FROM nodes WHERE id = $1", node)
            self.assertEqual(row["removal_state"], "uninstalled")
            self.assertIsNotNone(row["agent_removed_at"])
            self.assertIsNone(row["goodbye_secret_hash"])
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM nodes"), 2)  # not deleted
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM audit_log WHERE action = 'node.agent_removed' AND resource_id = $1",
                                                 str(node)), 1)
            self.assertIsNone(await conn.fetchval("SELECT agent_removed_at FROM nodes WHERE id = $1", other))
            counts = await node_status.fleet_counts(conn)
        self.assertEqual(counts["total"], 1)  # no longer managed
        with self.assertRaises(HTTPException) as replay:
            await agent_presence.agent_removed("srv-11", self.pool, secret)
        self.assertEqual(replay.exception.status_code, 403)

        page = await self.listing()  # the device is back in Discovered, with the note
        self.assertEqual(page["total"], 1)
        self.assertEqual(page["rows"][0]["agent_removed"]["node"], str(node))
        line = await agent_presence.node_presence("srv-11", self.pool, self.user)
        self.assertIsNotNone(line["agentRemovedAt"])

        # the agent installed again: the node is active, the note gone, and a new secret can be claimed
        async with self.pool.acquire() as conn:
            await node_removal.reactivate_if_reinstalled(conn, node, "srv-11")
            self.assertIsNone(await conn.fetchval("SELECT agent_removed_at FROM nodes WHERE id = $1", node))
        self.assertIn("secret", await agent_presence.claim_goodbye_secret("srv-11", self.pool))
        self.assertEqual((await self.listing())["total"], 0)

    async def test_a_merged_device_shows_the_removal_by_any_member(self):
        # the live case: the device's lead is a manual row (an address only), its neighbor member has the MAC and its
        # probe member the PTR name - the node is found by a member's keys, not only by the lead's
        by_mac = await self.node("srv-31", "02:A7:00:00:00:31", "10.0.0.99")   # its address changed since
        by_ptr = await self.node("srv-32", "02:A7:00:00:00:99", "10.0.0.98")
        async with self.pool.acquire() as conn:
            # a full DNS name only (the node's name with the domain it reports), never a short name
            await conn.execute("UPDATE nodes SET domain = 'example.com' WHERE id = $1", by_ptr)
            for ip in ("10.0.0.31", "10.0.0.32"):
                await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, ip) VALUES ($1, 'manual', $2)""",
                                   "manual:" + ip, ip)
        await self.seen("neighbor", "02a700000031", "10.0.0.31")
        await self.seen("probe", None, "10.0.0.32", ptr="srv-32.example.com")
        for name, node in (("srv-31", by_mac), ("srv-32", by_ptr)):
            secret = (await agent_presence.claim_goodbye_secret(name, self.pool))["secret"]
            await agent_presence.agent_removed(name, self.pool, secret)
        page = await self.listing()
        self.assertEqual(page["total"], 2)  # one row per device
        removed = {row["ip"]: (row["source"], (row["agent_removed"] or {}).get("node")) for row in page["rows"]}
        self.assertEqual(removed, {"10.0.0.31": ("manual", str(by_mac)), "10.0.0.32": ("manual", str(by_ptr))})

    async def test_an_address_alone_does_not_match_a_node_whose_mac_differs(self):
        node = await self.node("srv-41", "02:A7:00:00:00:41", "10.0.0.41")
        await self.seen("neighbor", "02a7000000ff", "10.0.0.41")  # another device on the reused address
        secret = (await agent_presence.claim_goodbye_secret("srv-41", self.pool))["secret"]
        await agent_presence.agent_removed("srv-41", self.pool, secret)
        rows = (await self.listing())["rows"]
        self.assertEqual([row["agent_removed"] for row in rows], [None])
        self.assertTrue(node)

    async def test_a_console_removal_keeps_its_own_flow(self):
        node = await self.node("srv-13", "02:A7:00:00:00:13", "10.0.0.13")
        secret = (await agent_presence.claim_goodbye_secret("srv-13", self.pool))["secret"]
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE nodes SET removal_state = 'uninstall_pending' WHERE id = $1", node)
        await agent_presence.agent_removed("srv-13", self.pool, secret)
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT removal_state, agent_removed_at FROM nodes WHERE id = $1", node)
        self.assertEqual((row["removal_state"], row["agent_removed_at"]), ("uninstall_pending", None))

    async def test_lost_only_with_fresh_evidence_and_one_event(self):
        lost = await self.node("srv-21", "02:A7:00:00:00:21", "10.0.0.21", "now() - interval '5 days'")
        quiet = await self.node("srv-22", "02:A7:00:00:00:22", "10.0.0.22", "now() - interval '5 days'")
        recent = await self.node("srv-23", "02:A7:00:00:00:23", "10.0.0.23", "now() - interval '1 day'")
        probed = await self.node("srv-24", "02:A7:00:00:00:24", "10.0.0.24", "now() - interval '5 days'")
        host = await self.seen("neighbor", "02a700000021", "10.0.0.21")                         # alive by its MAC
        await self.seen("neighbor", "02a700000022", "10.0.0.22", "now() - interval '6 days'")  # older than its contact
        await self.seen("neighbor", "02a700000023", "10.0.0.23")                                # silent < 3 days
        await self.seen("probe", None, "10.0.0.24", ptr="srv-24.example.com")                   # address + PTR name
        await self.seen("probe", None, "10.0.0.22")                                             # an address alone: no

        self.assertEqual(await agent_presence.mark_lost(self.pool), {"started": 2, "ended": 0, "alertFailures": 0})
        self.assertEqual(sorted(data["hostname"] for event, data in self.events if event == "agent_lost"), ["srv-21", "srv-24"])
        page = await agent_presence.list_lost(db=self.pool, _user=self.user)
        self.assertEqual(page["total"], 2)
        self.assertEqual({row["node"] for row in page["rows"]}, {str(lost), str(probed)})
        self.assertEqual(next(r for r in page["rows"] if r["node"] == str(lost))["evidence"]["host"], str(host))
        self.assertTrue((await agent_presence.node_presence("srv-21", self.pool, self.user))["lost"])
        self.assertFalse((await agent_presence.node_presence("srv-22", self.pool, self.user))["lost"])
        self.assertFalse((await agent_presence.node_presence("srv-23", self.pool, self.user))["lost"])

        agent_presence._next_check = datetime.min.replace(tzinfo=timezone.utc)
        self.assertEqual(await agent_presence.mark_lost(self.pool), {"started": 0, "ended": 0, "alertFailures": 0})  # one event, not again
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE nodes SET last_seen = now() WHERE id = $1", lost)  # it reports again
        agent_presence._next_check = datetime.min.replace(tzinfo=timezone.utc)
        self.assertEqual(await agent_presence.mark_lost(self.pool), {"started": 0, "ended": 1, "alertFailures": 0})

        # Off: nothing is lost; the setting is audited
        await agent_presence.put_settings(agent_presence.PresenceSettings(lostDays=None), self.pool, self.user)
        self.assertEqual((await agent_presence.get_settings(self.pool, self.user))["lost"], 0)
        await agent_presence.put_settings(agent_presence.PresenceSettings(lostDays=7), self.pool, self.user)
        self.assertEqual((await agent_presence.get_settings(self.pool, self.user))["lost"], 0)  # 5 days < 7
        await agent_presence.put_settings(agent_presence.PresenceSettings(lostDays=3), self.pool, self.user)
        self.assertEqual((await agent_presence.get_settings(self.pool, self.user))["lost"], 1)

    async def test_reinstall_goes_to_a_lost_agents_device_only(self):
        node = await self.node("srv-31", "02:A7:00:00:00:31", "10.0.0.31", "now() - interval '5 days'")
        host = await self.seen("neighbor", "02a700000031", "10.0.0.31")
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE client_push_settings SET enabled = true")
            credential = await conn.fetchval("""INSERT INTO discovery_credentials (name, kind, username, secret)
                                                VALUES ('Example', 'ssh', 'svc-octofleet', '\\x00') RETURNING id""")
        request = mock.Mock(headers={}, client=None)
        body = client_push.PushCreate(credentialId=credential, transport="ssh")
        with self.assertRaises(HTTPException) as has_agent:
            await client_push.queue_push(host, body, request, self.pool, self.user)
        self.assertEqual(has_agent.exception.status_code, 409)
        await agent_presence.mark_lost(self.pool)
        body.reinstall = True
        try:
            await client_push.queue_push(host, body, request, self.pool, self.user)
        except HTTPException as error:
            self.assertNotEqual(getattr(error.detail, "get", lambda _: None)("code"), "has_agent")  # past the agent check
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE nodes SET agent_lost_at = NULL WHERE id = $1", node)
        with self.assertRaises(HTTPException) as not_lost:
            await client_push.queue_push(host, body, request, self.pool, self.user)
        # the form says which node has the agent, and links it by its id
        self.assertEqual(not_lost.exception.detail, {"code": "has_agent", "message": "10.0.0.31 already has an agent: srv-31",
                                                     "target": "10.0.0.31", "node": {"id": str(node), "hostname": "srv-31"}})

    async def bell_rows(self):
        async with self.pool.acquire() as conn:
            return [dict(row) for row in await conn.fetch(
                "SELECT event_type, event_data, status, rule_id FROM alert_history ORDER BY created_at")]

    async def audit(self, action):
        async with self.pool.acquire() as conn:
            return await conn.fetch("SELECT resource_id, details FROM audit_log WHERE action = $1 ORDER BY id", action)

    async def test_lost_and_back_are_logged_audited_and_in_the_bell(self):
        # L1: a lost agent was silent - only agent_lost_at, and an alert only if a rule existed
        node = await self.node("srv-51", "02:A7:00:00:00:51", "10.0.0.51", "now() - interval '5 days'")
        await self.seen("neighbor", "02a700000051", "10.0.0.51")
        with self.assertLogs("agent_presence", "INFO") as logs:
            self.assertEqual(await agent_presence.mark_lost(self.pool), {"started": 1, "ended": 0, "alertFailures": 0})
        line = next(line for line in logs.output if "agent_presence: lost" in line)
        self.assertRegex(line, rf"lost node={node} host=srv-51 last_seen=\d{{4}}-\d\d-\d\dT\d\d:\d\dZ seen_by=neighbor$")
        lost = await self.audit("node.agent_lost")
        self.assertEqual([row["resource_id"] for row in lost], [str(node)])
        bell = await self.bell_rows()  # no alert rule exists: the bell has it anyway
        self.assertEqual(len(bell), 1)
        self.assertEqual((bell[0]["event_type"], bell[0]["status"], bell[0]["rule_id"]), ("agent_lost", "sent", None))
        data = json.loads(bell[0]["event_data"])
        self.assertEqual(data["node"], str(node))
        self.assertTrue(data["message"].startswith("Agent lost: srv-51 is on the network"))
        self.assertEqual([event for event, _ in self.events], ["agent_lost"])  # alert rules still get the event

        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE nodes SET last_seen = now() WHERE id = $1", node)  # it reports again
        agent_presence._next_check = datetime.min.replace(tzinfo=timezone.utc)
        with self.assertLogs("agent_presence", "INFO") as logs:
            self.assertEqual((await agent_presence.mark_lost(self.pool))["ended"], 1)
        self.assertTrue(any(f"agent_presence: back node={node} host=srv-51" in line for line in logs.output))
        self.assertEqual([row["resource_id"] for row in await self.audit("node.agent_back")], [str(node)])
        self.assertEqual(len(await self.bell_rows()), 1)  # the bell only says when it is lost

    async def test_the_bell_can_be_switched_off_and_a_rule_is_not_doubled(self):
        await agent_presence.put_settings(agent_presence.PresenceSettings(lostDays=3, notifyBell=False), self.pool, self.user)
        self.assertFalse((await agent_presence.get_settings(self.pool, self.user))["notifyBell"])
        # left out of a later save: unchanged
        await agent_presence.put_settings(agent_presence.PresenceSettings(lostDays=4), self.pool, self.user)
        self.assertFalse((await agent_presence.get_settings(self.pool, self.user))["notifyBell"])
        await self.node("srv-52", "02:A7:00:00:00:52", "10.0.0.52", "now() - interval '5 days'")
        await self.seen("neighbor", "02a700000052", "10.0.0.52")
        await agent_presence.mark_lost(self.pool)
        self.assertEqual(await self.bell_rows(), [])  # off
        self.assertEqual(len(await self.audit("node.agent_lost")), 1)  # still audited
        saved = await self.audit("discovery.agent_presence")
        self.assertEqual(json.loads(saved[-1]["details"])["before"], {"lostDays": 3, "notifyBell": False})

        # on, with an enabled agent_lost rule: the rule's history row is the bell's entry, no second one
        await agent_presence.put_settings(agent_presence.PresenceSettings(lostDays=4, notifyBell=True), self.pool, self.user)
        async with self.pool.acquire() as conn:
            channel = await conn.fetchval("""INSERT INTO alert_channels (name, channel_type, config) VALUES ('Example', 'webhook', '{}')
                                             RETURNING id""")
            await conn.execute("""INSERT INTO alert_rules (name, event_type, channel_id, enabled) VALUES ('Lost', 'agent_lost', $1, true)""",
                               channel)
        await self.node("srv-53", "02:A7:00:00:00:53", "10.0.0.53", "now() - interval '5 days'")
        await self.seen("neighbor", "02a700000053", "10.0.0.53")
        agent_presence._next_check = datetime.min.replace(tzinfo=timezone.utc)
        self.assertEqual((await agent_presence.mark_lost(self.pool))["started"], 1)
        self.assertEqual(await self.bell_rows(), [])  # the (mocked) rule writes it

    async def test_failed_alerts_are_counted_and_logged(self):
        async def broken(_pool, event, data):
            raise ConnectionError("webhook unreachable")
        await self.node("srv-54", "02:A7:00:00:00:54", "10.0.0.54", "now() - interval '5 days'")
        await self.seen("neighbor", "02a700000054", "10.0.0.54")
        with mock.patch.object(alert_notify, "trigger_alert", broken), self.assertLogs("agent_presence", "WARNING") as logs:
            result = await agent_presence.mark_lost(self.pool)
        self.assertEqual(result, {"started": 1, "ended": 0, "alertFailures": 1})
        self.assertTrue(any("agent_lost alert failed" in line and "error=ConnectionError" in line for line in logs.output))
        self.assertTrue(any("1 of 1 agent_lost alerts failed" in line for line in logs.output))
        async with self.pool.acquire() as conn:  # the node is marked anyway
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM nodes WHERE agent_lost_at IS NOT NULL"), 1)

    async def test_saving_the_setting_evaluates_at_once(self):
        # L2: "Lost now: 0" right after the save, but agent_lost_at stayed set until the 10-minute check
        node = await self.node("srv-55", "02:A7:00:00:00:55", "10.0.0.55", "now() - interval '5 days'")
        await self.seen("neighbor", "02a700000055", "10.0.0.55")
        await agent_presence.mark_lost(self.pool)  # the worker ran: lost, and its next check is 10 minutes away

        async def lost_at():
            async with self.pool.acquire() as conn:
                return await conn.fetchval("SELECT agent_lost_at FROM nodes WHERE id = $1", node)
        self.assertIsNotNone(await lost_at())
        answer = await agent_presence.put_settings(agent_presence.PresenceSettings(lostDays=7), self.pool, self.user)
        self.assertEqual(answer["lost"], 0)
        self.assertIsNone(await lost_at())  # at once, not after the worker's next check
        self.assertFalse((await agent_presence.node_presence(str(node), self.pool, self.user))["lost"])
        self.assertEqual([row["resource_id"] for row in await self.audit("node.agent_back")], [str(node)])
        answer = await agent_presence.put_settings(agent_presence.PresenceSettings(lostDays=3), self.pool, self.user)
        self.assertEqual(answer["lost"], 1)
        self.assertIsNotNone(await lost_at())
        await agent_presence.put_settings(agent_presence.PresenceSettings(lostDays=None), self.pool, self.user)  # Off
        self.assertIsNone(await lost_at())
