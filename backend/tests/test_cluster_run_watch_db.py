"""What the nodes' own event logs say during a run (cluster_run_watch), on a real TimescaleDB through the result route: a
quorum lost while a node restarted stops the run, the run's own restarts never do, an old agent is never asked, and a role
that did not move says why."""
import json
import os
import re
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cluster_move_hints as hints
import cluster_run as cr
import cluster_run_watch as watch
from tests.test_cluster_run_modes_db import ModeRunDb
from tests.test_cluster_run_states_db import step_result

LOCALES = Path(__file__).resolve().parents[2] / "frontend" / "src" / "locales"
CLU, SCM = watch.CLUSTERING, watch.SERVICE_MANAGER
T0 = datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc)
_record = iter(range(1, 10_000))


def event(number: int, at: datetime, provider: str = CLU, about: str = None, text: str = "text", log: str = "System") -> dict:
    return {"id": number, "time": at.isoformat(), "level": 1, "provider": provider, "log": log, "text": text, "about": about, "recordId": next(_record)}


def answer(events=(), **more) -> str:
    return json.dumps({"kind": "cluster_events_result", "events": list(events), "logs": [{"log": "System", "count": len(events)}], **more})


class Judge(unittest.TestCase):
    SPANS = watch.restarts([
        {"node": "N2", "step": "restart", "kind": "dispatch", "result": "handed_out", "at": T0 - timedelta(seconds=9)},  # its checks
        {"node": "N2", "step": "restart", "kind": "report", "result": "ok", "at": T0 - timedelta(seconds=5)},
        {"node": "N2", "step": "restart", "kind": "dispatch", "result": "handed_out", "at": T0},
        {"node": "N2", "step": "restart", "kind": "step_result", "result": "done", "at": T0 + timedelta(seconds=5)},
        {"node": "N2", "step": "maintenance_off", "kind": "report", "result": "ok", "at": T0 + timedelta(minutes=8)}])

    def judge(self, node, number, minutes, provider=CLU, about=None):
        return watch.judge(node, event(number, T0 + timedelta(minutes=minutes), provider, about), T0 - timedelta(hours=1), self.SPANS)

    def test_the_restart_of_a_run_never_stops_it(self):
        # as a real run's three nodes logged it, both boots of a cumulative update included
        for node, number, minutes, provider, about in (("N1", 1135, 1, CLU, "N2"), ("N3", 1135, 1, CLU, "n2.example.test"), ("N2", 7031, 6, SCM, None),
                                                       ("N2", 1177, 1, CLU, None), ("N2", 1135, 6, CLU, "N1")):
            self.assertIsNone(self.judge(node, number, minutes, provider, about), (node, number))

    def test_the_trouble_of_another_node_does(self):
        self.assertEqual(self.judge("N3", 1177, 3), "stop")
        self.assertEqual(self.judge("N3", 7031, 3, SCM), "stop")
        self.assertEqual(self.judge("N3", 1135, 3, CLU, "N1"), "warn")
        self.assertEqual(self.judge("N2", 1177, 30), "stop")  # long after its restart

    def test_what_is_not_the_runs(self):
        self.assertIsNone(self.judge("N3", 1177, -90))  # before it started
        self.assertIsNone(self.judge("N3", 1561, 3))    # a node with an older copy of the configuration waits
        self.assertIsNone(self.judge("N3", 1177, 3, "Another-Provider"))


class Hints(unittest.TestCase):
    def test_each_hint_is_found_by_its_code_or_event_in_any_language(self):
        for key, (codes, events, _, _) in hints.HINTS.items():
            for code in codes:
                for text in (f"Nicht verschoben. (0x{code:08X})", f"... failed: 0x{code:08x}."):
                    self.assertEqual(hints.hint({"id": 1, "provider": "x", "text": text}), key)
            for provider, number in events:
                self.assertEqual(hints.hint({"id": number, "provider": provider, "text": "-"}), key)
        self.assertEqual(hints.hint({"id": 1, "text": "no network (0x13AB)"}), "cluster_network")

    def test_no_clear_answer_no_hint(self):
        # 0x80048054: Microsoft publishes no meaning; 0x8007274C: the page gives two different answers; 0x800703EE: not on it
        for text in ("(0x80048054)", "(0x8007274C)", "(0x800703EE)", "Migration failed.", "VMID 5F2C80071398", None):
            self.assertIsNone(hints.hint({"id": 21024, "provider": hints.VMMS, "text": text}), text)

    @unittest.skipUnless(LOCALES.is_dir(), "backend/ alone")
    def test_the_page_has_the_same_words(self):
        for lang in ("en", "de", "es"):
            found = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))["clusterRuns"]["moveHints"]
            self.assertEqual(set(found), set(hints.HINTS), lang)
            if lang == "en":
                self.assertEqual({k: (v["cause"], v["action"]) for k, v in found.items()}, {k: v[2:] for k, v in hints.HINTS.items()})


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Dedicated test DB required")
class Watch(ModeRunDb):
    async def watched_run(self, nodes: int = 3, old: tuple = ()):
        run_id, plan = await self.confirmed_run(nodes)
        async with self.pool.acquire() as conn:
            for n in plan:
                await conn.execute("UPDATE nodes SET last_seen = NOW(), agent_capabilities = $2 WHERE id = $1::uuid", n["nodeId"],
                                   [] if n["name"] in old or n["position"] in old else ["cluster_events"])
            # the run's first question went out before the agents could do it: as if it began now
            await conn.execute("DELETE FROM cluster_run_node_events WHERE run_id = $1", run_id)
        return run_id, plan

    async def jobs(self, run_id) -> list:
        """The run's own jobs (the fixtures answer them): not the questions for events"""
        return [j for j in await super().jobs(run_id) if j["type"] != watch.JOB_TYPE]

    async def pending(self, run_id) -> dict:
        """On the way to a state the nodes have nothing to tell"""
        await self.all_answer(run_id)
        return await super().pending(run_id)

    async def asked(self, run_id, state: str = "waiting", purpose: str = "watch") -> dict:
        async with self.pool.acquire() as conn:
            return {r["node"]: str(r["instance_id"]) for r in await conn.fetch(
                "SELECT node, instance_id FROM cluster_run_node_events WHERE run_id = $1 AND state = $2 AND purpose = $3 ORDER BY id", run_id, state, purpose)}

    async def all_answer(self, run_id, events: dict = None) -> None:
        for node, instance in (await self.asked(run_id)).items():
            await self.answer(instance, answer((events or {}).get(node, ())))

    async def after_the_restart(self, run_id, plan):
        """The first node restarted; its checks are out, the others were asked for their events"""
        await self.at(run_id, plan, "boot_wait", "maintenance_off")
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_run_node_events SET queued_at = queued_at - interval '5 minutes' WHERE run_id = $1", run_id)
        await cr.upkeep_once(self.pool)

    async def answer_step(self, run_id, plan) -> None:
        """The run's own open check or step, never one of the event jobs"""
        async with self.pool.acquire() as conn:
            instance = str(await conn.fetchval("SELECT current_instance FROM cluster_runs WHERE id = $1", run_id))
        from tests.test_cluster_run_states_db import preview
        run = await self.row(run_id)
        await self.answer(instance, preview(str(run_id), plan[run["position"] - 1]["name"], run["current_step"], "would_do", booted="2099-01-01T00:00:00Z"))

    async def test_an_answer_after_the_wait_still_stops_the_run_at_the_next_step(self):
        """The node was busy with another job: its step went on without it, and what it saw is not lost"""
        run_id, plan = await self.watched_run()
        await self.after_the_restart(run_id, plan)
        asked = await self.asked(run_id)
        await self.answer(asked[plan[1]["name"]], answer())
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_run_node_events SET state = 'failed', reason_code = 'no_answer', answered_at = NOW() WHERE instance_id = $1::uuid",
                               asked[plan[2]["name"]])
        await self.answer(asked[plan[2]["name"]], answer([event(1177, datetime.now(timezone.utc))]))
        self.assertIn(plan[2]["name"], await self.asked(run_id, "read"))
        await self.answer_step(run_id, plan)
        run = await self.row(run_id)
        self.assertEqual(run["state"], "failed", await self.kinds(run_id))
        self.assertIn("quorum", run["reason"])

    async def test_a_quorum_lost_while_a_node_restarted_stops_the_run(self):
        """2026-12-25: the third node lost the quorum while the second restarted, was back a minute later, and the run went on"""
        run_id, plan = await self.watched_run()
        await self.after_the_restart(run_id, plan)
        asked = await self.asked(run_id)
        self.assertEqual(set(asked), {plan[1]["name"], plan[2]["name"]})  # not the node that still restarts
        now = datetime.now(timezone.utc)
        await self.answer(asked[plan[1]["name"]], answer([event(1135, now, about=plan[0]["name"])]))
        await self.answer(asked[plan[2]["name"]], answer([event(1135, now, about=plan[0]["name"]), event(1177, now)]))
        await self.answer_step(run_id, plan)
        run = await self.row(run_id)
        self.assertEqual(run["state"], "failed", await self.kinds(run_id))
        self.assertIn(f"{plan[2]['name']} lost its quorum at", run["reason"])
        self.assertIn("event 1177", run["reason"])

    async def test_an_answer_that_read_no_log_is_not_no_event(self):
        run_id, plan = await self.watched_run()
        await self.after_the_restart(run_id, plan)
        asked = await self.asked(run_id)
        await self.answer(asked[plan[1]["name"]], answer(logs=[]))
        await self.answer(asked[plan[2]["name"]], answer(logs=[{"log": "System", "count": 0, "absent": True}]))
        async with self.pool.acquire() as conn:
            rows = {r["node"]: (r["state"], r["reason_code"], r["reason"]) for r in await conn.fetch(
                "SELECT node, state, reason_code, reason FROM cluster_run_node_events WHERE run_id = $1 AND instance_id = ANY($2::uuid[])", run_id, list(asked.values()))}
        self.assertEqual(rows, {plan[1]["name"]: ("failed", "not_read", "no log was read"), plan[2]["name"]: ("failed", "not_read", "System: not there")})
        # said once per node, and named on the page until a later answer covers the time
        self.assertEqual((await self.kinds(run_id)).count(("cluster_event", "not_read")), 2)
        self.assertEqual([(r["node"], r["reason"]) for r in (await self.view(run_id))["eventReads"]],
                         [(plan[1]["name"], "no log was read"), (plan[2]["name"], "System: not there")])

        async def again(node, text) -> None:
            async with self.pool.acquire() as conn:
                async with conn.transaction():
                    await watch._ask(conn, await self.row(run_id, conn), watch.WATCH, [node], {node["name"]: T0})
            await self.answer((await self.asked(run_id))[node["name"]], text)
        await again(plan[1], answer(logs=[]))
        self.assertEqual((await self.kinds(run_id)).count(("cluster_event", "not_read")), 2)
        await again(plan[1], answer())
        self.assertEqual({r["node"] for r in (await self.view(run_id))["eventReads"]}, {plan[2]["name"]})

    async def test_the_normal_restart_goes_on(self):
        run_id, plan = await self.watched_run()
        await self.after_the_restart(run_id, plan)
        now = datetime.now(timezone.utc)
        await self.all_answer(run_id, {n["name"]: [event(1135, now, about=plan[0]["name"])] for n in plan[1:]})
        await self.answer_step(run_id, plan)
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"]), ("waiting", "confirm"), run["reason"])
        self.assertNotIn("cluster_event", [k for k, _ in await self.kinds(run_id)])

    async def test_a_node_that_dropped_out_is_said_and_the_run_goes_on(self):
        run_id, plan = await self.watched_run()
        await self.after_the_restart(run_id, plan)
        gone = event(1135, datetime.now(timezone.utc), about=plan[1]["name"])
        await self.all_answer(run_id, {plan[2]["name"]: [gone]})
        await self.answer_step(run_id, plan)
        self.assertEqual((await self.row(run_id))["phase"], "confirm")
        view = await self.view(run_id)
        self.assertEqual([(r["node"], [e["id"] for e in r["events"]]) for r in view["eventReads"]], [(plan[2]["name"], [1135])])
        self.assertEqual((await self.kinds(run_id)).count(("cluster_event", "warn")), 1)

    async def test_the_step_waits_a_moment_for_the_answers(self):
        run_id, plan = await self.watched_run()
        await self.after_the_restart(run_id, plan)
        await self.answer_step(run_id, plan)
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"], run["current_instance"]), ("running", "preview", None))
        await self.all_answer(run_id)
        self.assertEqual((await self.row(run_id))["phase"], "confirm")
        # and the late one that brings bad news still stops it while it waits for the click
        run_id, plan = await self.watched_run()
        await self.after_the_restart(run_id, plan)
        late = (await self.asked(run_id))[plan[2]["name"]]
        await self.answer((await self.asked(run_id))[plan[1]["name"]], answer())
        await self.answer_step(run_id, plan)
        await self.expire(run_id)
        await cr.upkeep_once(self.pool)
        run = await self.row(run_id)
        self.assertEqual((run["phase"], run["state"]), ("confirm", "waiting"), run["reason"])
        self.assertIn(("cluster_event", "no_answer"), await self.kinds(run_id))
        await self.answer(late, answer([event(1177, datetime.now(timezone.utc))]))
        run = await self.row(run_id)
        self.assertEqual(run["state"], "failed")
        self.assertIn("quorum", run["reason"])

    async def test_a_stop_while_it_waits_for_the_answers(self):
        run_id, plan = await self.watched_run()
        await self.after_the_restart(run_id, plan)
        await self.answer_step(run_id, plan)
        await self.stop(run_id, "wrong day")
        self.assertEqual((await self.row(run_id))["state"], "stopped")

    async def test_an_old_agent_is_never_asked_and_the_run_goes_on_as_before(self):
        run_id, plan = await self.watched_run(old=(1, 2, 3))
        await self.after_the_restart(run_id, plan)
        self.assertEqual(await self.asked(run_id), {})
        self.assertNotIn(watch.JOB_TYPE, [j["type"] for j in await super().jobs(run_id)])
        await self.answer_step(run_id, plan)
        self.assertEqual((await self.row(run_id))["phase"], "confirm")
        view = await self.view(run_id)
        self.assertEqual([(r["node"], r["reasonCode"]) for r in view["eventReads"]], [(n["name"], "agent_too_old") for n in plan])
        for n in view["plan"]:
            n.setdefault("reason", "-")
        self.assertIn(f"Cluster events not read on: {plan[0]['name']}, {plan[1]['name']}, {plan[2]['name']}", cr.as_text(view))

    async def test_a_role_that_did_not_move_says_why(self):
        run_id, plan = await self.watched_run(old=(3,))
        await self.at(run_id, plan, "execute", "drain", picked=True)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_run_node_events SET state = 'read' WHERE state = 'waiting'")
            instance = str(await conn.fetchval("SELECT current_instance FROM cluster_runs WHERE id = $1", run_id))
        await self.answer(instance, step_result(str(run_id), "drain", "failed"), False)
        self.assertEqual((await self.row(run_id))["state"], "failed")  # its end waits for nothing
        asked = await self.asked(run_id, purpose="moves")
        self.assertEqual(set(asked), {plan[0]["name"], plan[1]["name"]})
        why = event(21024, datetime.now(timezone.utc), hints.VMMS, text="Migration of 'VM1' failed: not enough memory (0x8007000E)", log=hints.VMMS + "-Admin")
        await self.answer(asked[plan[1]["name"]], answer([why, {"id": "x"}, "no event"]))
        await self.answer(asked[plan[0]["name"]], json.dumps({"kind": "cluster_events_result", "events": [], "logs": [{"log": "a", "error": "denied"}]}))
        view = await self.view(run_id)
        reads = {r["node"]: r for r in view["eventReads"] if r["purpose"] == "moves"}
        self.assertEqual([(e["id"], e["hint"]) for e in reads[plan[1]["name"]]["events"]], [(21024, "memory")])
        self.assertEqual((reads[plan[0]["name"]]["state"], reads[plan[0]["name"]]["reason"]), ("failed", "a: denied"))
        self.assertEqual(reads[plan[2]["name"]]["reasonCode"], "agent_too_old")
        for n in view["plan"]:
            n.setdefault("reason", "-")
        text = cr.as_text(view)
        self.assertRegex(text, rf"{re.escape(plan[1]['name'])} \S+ event 21024: Migration of 'VM1' failed")
        self.assertIn("hint: The other node did not have enough free memory.", text)
        self.assertIn(hints.SOURCE, text)

    async def test_what_a_drain_waits_for(self):
        run_id, plan = await self.watched_run()
        await self.at(run_id, plan, "execute", "drain", picked=True)
        async with self.pool.acquire() as conn:
            instance = str(await conn.fetchval("SELECT current_instance FROM cluster_runs WHERE id = $1", run_id))
            body = {"roles": [{"name": "SDDC Group", "type": 123}, 7], "resources": [{"name": "Health", "type": "Health Service", "role": "SDDC Group", "state": 130},
                                                                                       {"name": "done", "state": 2}]}
            self.assertTrue(await watch.on_progress(conn, instance, body))
            self.assertFalse(await watch.on_progress(conn, "00000000-0000-0000-0000-000000000001", body))
        state = (await self.view(run_id))["drainState"]
        self.assertEqual(([r["name"] for r in state["roles"]], [r["name"] for r in state["resources"]]), (["SDDC Group"], ["Health"]))
        await self.answer(instance, step_result(str(run_id), "drain"))
        self.assertIsNone((await self.view(run_id))["drainState"])
        async with self.pool.acquire() as conn:
            self.assertFalse(await watch.on_progress(conn, instance, body))


del ModeRunDb  # its own tests run in its module
