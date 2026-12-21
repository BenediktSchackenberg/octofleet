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

    async def seen(self, source, mac, ip, last_seen="now()", ptr=None, reachable=None):
        """A discovery row; a neighbor row was Reachable at its last report unless `reachable` says otherwise
        (an SQL time, or "NULL": only ever Stale)"""
        reachable = reachable or (last_seen if source == "neighbor" else "NULL")
        async with self.pool.acquire() as conn:
            return await conn.fetchval(f"""
                INSERT INTO discovery_hosts (identity_key, source, mac, ip, last_seen, details, reachable_at)
                VALUES ($1, $2, $3, $4, {last_seen}, $5::jsonb, {reachable}) RETURNING id""",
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
        line = next(line for line in logs.output if ":lost node=" in line)
        # the formatter names the module: the message does not again (it said "agent_presence: agent_presence: lost")
        self.assertNotIn("agent_presence: ", line)
        self.assertRegex(line, rf"lost node={node} host=srv-51 last_seen=\d{{4}}-\d\d-\d\dT\d\d:\d\dZ seen_by=neighbor"
                               r" limit=3 rule=server$")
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
        self.assertTrue(any(f"agent_presence:back node={node} host=srv-51" in line for line in logs.output))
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
        self.assertEqual(json.loads(saved[-1]["details"])["before"], {"lostDays": 3, "lostDaysWorkstation": 30, "notifyBell": False})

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


    # --- the limit per kind and per group, the evidence rules (user 2026-12-20: "sure it works" without 30 days) ---

    async def kind(self, node, os_name, role=None):
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE nodes SET os_name = $2 WHERE id = $1", node, os_name)
            if role is not None:
                await conn.execute("INSERT INTO system_current (node_id, domain_role) VALUES ($1, $2)", node, role)

    async def limit(self, node):
        return (await agent_presence.node_presence(str(node), self.pool, self.user))["lostAfter"]

    async def lost_set(self):
        agent_presence._next_check = datetime.min.replace(tzinfo=timezone.utc)
        await agent_presence.mark_lost(self.pool)
        async with self.pool.acquire() as conn:
            return {row["hostname"] for row in await conn.fetch("SELECT hostname FROM nodes WHERE agent_lost_at IS NOT NULL")}

    async def group(self, name, parent=None):
        async with self.pool.acquire() as conn:
            return await conn.fetchval("INSERT INTO groups (name, parent_id) VALUES ($1, $2) RETURNING id", name, parent)

    async def member(self, group, node):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO device_groups (group_id, node_id) VALUES ($1, $2)", group, node)

    async def silent(self, name, n, days, os_name=None, role=None):
        """a node silent for `days`, its device Reachable on the network now"""
        mac = f"02:A8:00:00:00:{n:02X}"
        node = await self.node(name, mac, f"10.1.0.{n}", f"now() - interval '{days} days'")
        await self.seen("neighbor", mac.replace(":", "").lower(), f"10.1.0.{n}")
        if os_name:
            await self.kind(node, os_name, role)
        return node

    async def test_each_kind_has_its_own_limit(self):
        await self.silent("srv-5d", 1, 5, "Microsoft Windows Server 2025 Datacenter", "Member Server")
        await self.silent("dc-5d", 2, 5, "Microsoft Windows Server 2025 Standard", "Primary Domain Controller")
        await self.silent("linux-5d", 3, 5, "Ubuntu")
        await self.silent("noos-5d", 4, 5)
        ws20 = await self.silent("wks-20d", 5, 20, "Microsoft Windows 11 Pro", "Member Workstation")   # two weeks' leave
        await self.silent("wks-35d", 6, 35, "Microsoft Windows 11 Pro", "Member Workstation")
        await self.silent("wks-alone-29d", 7, 29, "Microsoft Windows 10 Pro", "Standalone Workstation")
        await self.silent("wks-norole-20d", 8, 20, "Microsoft Windows 11 Pro")                           # before its first report
        await self.silent("srv-norole-5d", 9, 5, "Microsoft Windows Server 2022 Standard")
        self.assertEqual(await self.lost_set(), {"srv-5d", "dc-5d", "linux-5d", "noos-5d", "wks-35d", "srv-norole-5d"})
        self.assertEqual(await self.limit(ws20), {"days": 30, "rule": "workstation", "group": None, "groupName": None})
        settings = await agent_presence.get_settings(self.pool, self.user)
        self.assertEqual((settings["lostDays"], settings["lostDaysWorkstation"]), (3, 30))
        self.assertEqual(settings["nodes"], {"server": 5, "workstation": 4})
        self.assertEqual(settings["lost"], 6)

        # each kind on its own, Off included; a field left out is unchanged
        await agent_presence.put_settings(agent_presence.PresenceSettings(lostDaysWorkstation=14), self.pool, self.user)
        self.assertEqual(await self.lost_set(), {"srv-5d", "dc-5d", "linux-5d", "noos-5d", "wks-35d", "srv-norole-5d",
                                                  "wks-20d", "wks-alone-29d", "wks-norole-20d"})
        await agent_presence.put_settings(agent_presence.PresenceSettings(lostDays=None), self.pool, self.user)
        self.assertEqual(await self.lost_set(), {"wks-35d", "wks-20d", "wks-alone-29d", "wks-norole-20d"})
        await agent_presence.put_settings(agent_presence.PresenceSettings(lostDaysWorkstation=None), self.pool, self.user)
        self.assertEqual(await self.lost_set(), set())
        self.assertEqual((await self.limit(ws20))["days"], None)
        await agent_presence.put_settings(agent_presence.PresenceSettings(lostDays=3, lostDaysWorkstation=30), self.pool, self.user)
        self.assertEqual(len(await self.lost_set()), 6)
        # a save that changes nothing writes no audit entry; the four saves above wrote one each
        before = len(await self.audit("discovery.agent_presence"))
        await agent_presence.put_settings(agent_presence.PresenceSettings(lostDays=3, lostDaysWorkstation=30), self.pool, self.user)
        self.assertEqual(len(await self.audit("discovery.agent_presence")), before)
        self.assertEqual(before, 4)

    async def test_only_a_reachable_sighting_after_the_margin_counts(self):
        # the vacation case: the notebook's MAC stays Stale in a neighbor's ARP table long after it left
        stale = await self.node("srv-stale", "02:A9:00:00:00:01", "10.2.0.1", "now() - interval '5 days'")
        await self.seen("neighbor", "02a900000001", "10.2.0.1", reachable="NULL")
        # shut down right after its last report: Reachable 10 minutes later is the same shutdown, not a lost agent
        await self.node("srv-shutdown", "02:A9:00:00:00:02", "10.2.0.2", "now() - interval '5 days'")
        await self.seen("neighbor", "02a900000002", "10.2.0.2", last_seen="now()",
                        reachable="now() - interval '5 days' + interval '10 minutes'")
        await self.node("srv-margin", "02:A9:00:00:00:03", "10.2.0.3", "now() - interval '5 days'")
        await self.seen("neighbor", "02a900000003", "10.2.0.3", last_seen="now()",
                        reachable="now() - interval '5 days' + interval '31 minutes'")
        # AD and probe follow the same margin
        await self.node("srv-ad-early", "02:A9:00:00:00:04", "10.2.0.4", "now() - interval '5 days'")
        async with self.pool.acquire() as conn:
            guid = uuid.uuid4()
            await conn.execute("UPDATE nodes SET ad_object_guid = $1 WHERE hostname = 'srv-ad-early'", str(guid))
            await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, last_seen, last_logon, details)
                                  VALUES ($1, 'ad', now(), now() - interval '5 days' + interval '5 minutes', '{}')""", f"ad:{guid}")
        await self.node("srv-probe", "02:A9:00:00:00:05", "10.2.0.5", "now() - interval '5 days'")
        await self.seen("probe", None, "10.2.0.5", ptr="srv-probe.example.com")
        self.assertEqual(await self.lost_set(), {"srv-margin", "srv-probe"})
        self.assertFalse((await agent_presence.node_presence(str(stale), self.pool, self.user))["lost"])

    async def test_a_neighbor_report_records_only_reachable_entries(self):
        async def enabled(conn, node_id):
            return True
        N = agentless_discovery.Neighbor

        async def report(*entries):
            body = agentless_discovery.NeighborReport(nodeId="reporter", neighbors=[
                N(ip=ip, mac=mac, interface="eth0", state=state, prefixLength=24) for ip, mac, state in entries])
            with mock.patch.object(agentless_discovery, "neighbor_enabled", enabled):
                await agentless_discovery.report_neighbors(body, db=self.pool, _user=None)

        async def reachable_at():
            async with self.pool.acquire() as conn:
                return {row["mac"]: row["reachable_at"] for row in
                        await conn.fetch("SELECT mac, reachable_at FROM discovery_hosts WHERE source = 'neighbor'")}
        # Windows writes Reachable, Linux REACHABLE; Stale, Delay, Probe and no state are no proof
        await report(("10.3.0.1", "02:AA:00:00:00:01", "Reachable"), ("10.3.0.2", "02:AA:00:00:00:02", "REACHABLE"),
                     ("10.3.0.3", "02:AA:00:00:00:03", "Stale"), ("10.3.0.4", "02:AA:00:00:00:04", "DELAY"),
                     ("10.3.0.5", "02:AA:00:00:00:05", "Probe"), ("10.3.0.6", "02:AA:00:00:00:06", None))
        first = await reachable_at()
        self.assertEqual({mac for mac, at in first.items() if at}, {"02aa00000001", "02aa00000002"})
        # later Stale keeps the last Reachable time; a later Reachable moves it
        await report(("10.3.0.1", "02:AA:00:00:00:01", "Stale"), ("10.3.0.3", "02:AA:00:00:00:03", "Reachable"))
        second = await reachable_at()
        self.assertEqual(second["02aa00000001"], first["02aa00000001"])
        self.assertIsNotNone(second["02aa00000003"])
        self.assertIsNone(second["02aa00000004"])

    async def test_group_rules_nearest_first_then_the_longest(self):
        office = await self.group("Office")
        field = await self.group("Field staff", office)
        lab = await self.group("Lab VMs")
        short = await self.group("Short")
        a = await self.silent("wks-field-40d", 1, 40, "Microsoft Windows 11 Pro", "Member Workstation")
        b = await self.silent("wks-office-40d", 2, 40, "Microsoft Windows 11 Pro", "Member Workstation")
        c = await self.silent("srv-lab-90d", 3, 90, "Ubuntu")
        d = await self.silent("srv-two-8d", 4, 8, "Ubuntu")
        e = await self.silent("linux-desktop-10d", 5, 10, "CachyOS Linux")
        await self.member(field, a)
        await self.member(office, b)
        await self.member(lab, c)
        await self.member(short, d)
        await self.member(lab, d)          # two groups at the same distance: Off wins
        for group, days in ((office, 60), (field, 45), (lab, None), (short, 7)):
            await agent_presence.put_group_rule(group, agent_presence.GroupRule(lostDays=days), self.pool, self.user)
        self.assertEqual(await self.lost_set(), {"linux-desktop-10d"})        # 40 < 45 and < 60; Lab off; Linux 3 days
        self.assertEqual(await self.limit(a), {"days": 45, "rule": "group", "group": str(field), "groupName": "Field staff"})
        self.assertEqual((await self.limit(b))["days"], 60)                      # subgroups inherit, the parent's own node too
        self.assertEqual((await self.limit(d))["days"], None)
        # the same distance, two limits: the longer one
        await agent_presence.put_group_rule(lab, agent_presence.GroupRule(lostDays=30), self.pool, self.user)
        self.assertEqual((await self.limit(d))["days"], 30)
        self.assertEqual(await self.lost_set(), {"linux-desktop-10d", "srv-lab-90d"})
        # without the subgroup's rule its node follows the parent's
        await agent_presence.delete_group_rule(field, self.pool, self.user)
        self.assertEqual(await self.limit(a), {"days": 60, "rule": "group", "group": str(office), "groupName": "Office"})
        # a group's rule goes with the group: its nodes follow their kind again
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM device_groups WHERE group_id = $1", office)
            await conn.execute("UPDATE groups SET parent_id = NULL WHERE parent_id = $1", office)
            await conn.execute("DELETE FROM groups WHERE id = $1", office)
        self.assertEqual((await self.limit(b))["rule"], "workstation")
        self.assertIn("wks-office-40d", await self.lost_set())
        settings = await agent_presence.get_settings(self.pool, self.user)
        self.assertEqual([(r["name"], r["lostDays"], r["nodes"]) for r in settings["groupRules"]],
                         [("Lab VMs", 30, 2), ("Short", 7, 0)])  # c, and d under Lab (its limit), not Short
        with self.assertRaises(HTTPException) as unknown:
            await agent_presence.put_group_rule(uuid.uuid4(), agent_presence.GroupRule(lostDays=5), self.pool, self.user)
        self.assertEqual(unknown.exception.status_code, 404)
        with self.assertRaises(HTTPException):
            await agent_presence.delete_group_rule(field, self.pool, self.user)
        self.assertEqual(len(await self.audit("discovery.agent_presence_group")), 6)

    async def test_an_upgrade_keeps_off_and_gives_workstations_30_days(self):
        async def upgrade_from(lost_days):
            async with self.pool.acquire() as conn:
                await conn.execute("ALTER TABLE agent_presence_settings DROP COLUMN lost_days_workstation")
                await conn.execute("UPDATE agent_presence_settings SET lost_days = $1", lost_days)
            await agent_presence.ensure_schema(self.pool)
            async with self.pool.acquire() as conn:
                return tuple(await conn.fetchrow("SELECT lost_days, lost_days_workstation FROM agent_presence_settings"))
        self.assertEqual(await upgrade_from(None), (None, None))   # Off stays Off for every kind
        self.assertEqual(await upgrade_from(7), (7, 30))
        self.assertEqual(await upgrade_from(3), (3, 30))
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE agent_presence_settings SET lost_days_workstation = 12")
        await agent_presence.ensure_schema(self.pool)               # a restart changes nothing
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT lost_days_workstation FROM agent_presence_settings"), 12)

    async def test_ten_thousand_nodes(self):
        """10,000 nodes, 2,000 silent for 5 days (half of them workstations), 60 nested groups with rules: the worker's
        check, the settings page and a node page stay fast (printed; the bounds are generous for CI)"""
        import time
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO groups (name, parent_id) SELECT 'g' || i, NULL FROM generate_series(1, 20) i;
                INSERT INTO groups (name, parent_id) SELECT 'g' || p.name || '-' || i, p.id FROM groups p, generate_series(1, 2) i;
                INSERT INTO nodes (node_id, hostname, last_seen, os_name)
                SELECT 'n' || i, 'n' || i, CASE WHEN i <= 2000 THEN now() - interval '5 days' ELSE now() END,
                       CASE WHEN i % 2 = 0 THEN 'Microsoft Windows 11 Pro' ELSE 'Ubuntu' END
                  FROM generate_series(1, 10000) i;
                INSERT INTO network_current (node_id, adapters)
                SELECT id, jsonb_build_array(jsonb_build_object('macAddress', '02:BB:' || lpad(to_hex(substr(node_id, 2)::int), 8, '0'),
                       'ipv4Addresses', jsonb_build_array(jsonb_build_object('address', '10.9.0.1')))) FROM nodes;
                INSERT INTO discovery_hosts (identity_key, source, mac, ip, last_seen, reachable_at, details)
                SELECT 'neighbor:' || m, 'neighbor', m, '10.9.0.1', now(), now(), '{}'
                  FROM (SELECT '02bb' || lpad(to_hex(i), 8, '0') AS m FROM generate_series(1, 2000) i) x;
                INSERT INTO device_groups (group_id, node_id)
                SELECT (SELECT id FROM groups ORDER BY name OFFSET (substr(n.node_id, 2)::int % 60) LIMIT 1), n.id FROM nodes n;
                INSERT INTO agent_presence_group_rules (group_id, lost_days) SELECT id, 4 FROM groups WHERE parent_id IS NULL AND name < 'g15';
                ANALYZE;""")
        start = time.perf_counter()
        result = await agent_presence.evaluate(self.pool)
        worker = time.perf_counter() - start
        start = time.perf_counter()
        settings = await agent_presence.get_settings(self.pool, self.user)
        page = time.perf_counter() - start
        start = time.perf_counter()
        await agent_presence.node_presence("n1", self.pool, self.user)
        node = time.perf_counter() - start
        print(f"\n10,000 nodes: check {worker * 1000:.0f} ms ({result['started']} lost), settings {page * 1000:.0f} ms, "
              f"node page {node * 1000:.1f} ms; nodes per rule {settings['nodes']}, group rules {len(settings['groupRules'])}")
        self.assertEqual(settings["nodes"]["server"] + settings["nodes"]["workstation"]
                         + sum(r["nodes"] for r in settings["groupRules"]), 10000)
        self.assertGreater(result["started"], 0)
        self.assertLess(worker, 10)
        self.assertLess(page, 5)
        self.assertLess(node, 0.5)
