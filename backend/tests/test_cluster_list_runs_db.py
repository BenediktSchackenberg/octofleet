"""The cluster list's "Cluster run" on a real TimescaleDB (cluster_inventory.LIST_SQL, list_run): what each state of a run
says, a kill switch, the newest real run that failed or was stopped, the order (active runs first) with search and paging."""
import json
import os
import unittest
from datetime import datetime, timedelta, timezone

import cluster_inventory
import cluster_run as cr
import cluster_run_hold as hold
from tests.test_cluster_run_modes_db import ModeRunDb


def step(name: str, decision: str = "would_do", **more) -> dict:
    return {"step": name, "decision": decision, **more}


class RunStatus(unittest.TestCase):
    def test_each_state_and_phase(self):
        cases = (("running", "execute", False, "running"), ("running", None, False, "running"), ("stopping", "execute", False, "running"),
                 ("waiting", "confirm", False, "waiting_for_you"), ("waiting", "restart_ok", False, "waiting_for_you"),
                 ("waiting", "held", False, "waiting_for_you"), ("waiting", "held", True, "on_hold"), ("running", "execute", True, "on_hold"),
                 ("waiting", "window", False, "window"), ("waiting", "storage_wait", False, "running"),
                 ("failed", None, True, "failed"), ("stopped", None, False, "stopped"), ("finished", None, True, None))
        for state, phase, kill, status in cases:
            with self.subTest(state=state, phase=phase, kill=kill):
                self.assertEqual(cluster_inventory.run_status(state, phase, kill), status)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Dedicated test DB required")
class ClusterListRuns(ModeRunDb):
    async def list(self, limit: int = 50, offset: int = 0, search: str = None) -> list:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(cluster_inventory.LIST_SQL, limit, offset, search)
        self.totals = {r["total"] for r in rows}
        return [cluster_inventory.list_row(r) for r in rows]

    async def entry(self, cluster_id) -> dict:
        return next(c for c in await self.list() if c["id"] == str(cluster_id))

    async def ended(self, cluster_id, plan, mode: str, state: str, hours_ago: int, outcome: str = None):
        at = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
        async with self.pool.acquire() as conn:
            return await conn.fetchval("""
                INSERT INTO cluster_runs (cluster_id, cluster_name, mode, state, outcome, started_by, plan, position, started_at, finished_at)
                VALUES ($1, 'CLU', $2, $3, $4, 'admin', $5::jsonb, 1, $6, $6) RETURNING id
            """, cluster_id, mode, state, outcome or state, json.dumps(plan), at)

    async def test_a_confirmed_run_step_by_step(self):
        run_id, plan = await self.confirmed_run(2)
        cid = (await self.row(run_id))["cluster_id"]
        await self.at(run_id, plan, "confirm", "drain")
        run = (await self.entry(cid))["run"]
        self.assertEqual((run["id"], run["status"], run["step"], run["node"], run["position"], run["nodes"], run["mode"]),
                         (str(run_id), "waiting_for_you", "drain", plan[0]["name"], 1, 2, "confirm"))
        async with self.pool.acquire() as conn:
            asked = await conn.fetchval("SELECT MAX(at) FROM cluster_run_events WHERE run_id = $1 AND kind = 'waiting'", run_id)
        self.assertEqual(datetime.fromisoformat(run["since"]), asked)
        await self.click(run_id)
        run = (await self.entry(cid))["run"]
        self.assertEqual((run["status"], run["phase"], run["since"]), ("running", "execute", None))
        # its page shows the same place
        view = await self.view(run_id)
        self.assertEqual((view["phase"], view["currentStep"], view["position"]), (run["phase"], run["step"], run["position"]))
        run = await self.drive(run_id, plan)
        self.assertEqual(run["outcome"], "completed")
        self.assertIsNone((await self.entry(cid))["run"])  # it ended well: nothing to say

    async def test_a_run_that_waits_for_its_window(self):
        run_id, plan = await self.confirmed_run(2, window=False)
        await self.drive(run_id, plan, lambda r: r["phase"] == "window")
        run = (await self.entry((await self.row(run_id))["cluster_id"]))["run"]
        self.assertEqual((run["status"], run["phase"], run["node"]), ("window", "window", plan[0]["name"]))
        self.assertIsNotNone(run["since"])

    async def test_the_kill_switches(self):
        run_id, plan = await self.confirmed_run(2)
        cid = (await self.row(run_id))["cluster_id"]
        idle, _ = await self.cluster(2)
        await self.at(run_id, plan, "confirm", "drain")
        await self.kill(cid)
        entry = await self.entry(cid)
        self.assertEqual((entry["run"]["status"], entry["kill"]["scope"], entry["kill"]["by"]), ("on_hold", "cluster", "admin"))
        self.assertEqual((await self.entry(idle))["kill"], None)
        # off again: nothing goes on until a person lets it
        await self.kill(cid, False)
        entry = await self.entry(cid)
        self.assertEqual((entry["run"]["status"], entry["run"]["phase"], entry["kill"]), ("waiting_for_you", hold.PHASE, None))
        self.assertIsNotNone(entry["run"]["since"])
        await self.kill(None)
        self.assertEqual([(await self.entry(c))["kill"]["scope"] for c in (cid, idle)], ["global", "global"])
        self.assertIsNone((await self.entry(idle))["run"])

    async def test_a_pretend_run_is_not_held_and_never_counts_as_the_last_one(self):
        run_id, plan = await self.pretend_run()
        cid = (await self.row(run_id))["cluster_id"]
        await self.kill(cid)
        entry = await self.entry(cid)
        self.assertEqual((entry["run"]["status"], entry["run"]["mode"], entry["run"]["node"]), ("running", "pretend", plan[0]["name"]))
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_runs SET state = 'failed', finished_at = NOW() WHERE id = $1", run_id)
        self.assertIsNone((await self.entry(cid))["run"])
        failed = await self.ended(cid, plan, "confirm", "failed", 5)
        run = (await self.entry(cid))["run"]
        self.assertEqual((run["id"], run["status"]), (str(failed), "failed"))
        self.assertIsNotNone(run["finishedAt"])
        await self.ended(cid, plan, "auto", "stopped", 3)
        self.assertEqual((await self.entry(cid))["run"]["status"], "stopped")
        await self.ended(cid, plan, "confirm", "finished", 2, "completed")
        self.assertIsNone((await self.entry(cid))["run"])

    async def test_active_runs_first_then_by_name_also_over_pages_and_a_search(self):
        made = {}
        for name in ("Zulu", "alpha", "Mike", "bravo", "Yankee"):
            made[name], plan = await self.cluster(2)
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE failover_clusters SET name = $2 WHERE id = $1", made[name], name)
                if name in ("Zulu", "Yankee"):
                    await conn.execute("""INSERT INTO cluster_runs (cluster_id, mode, state, phase, started_by, plan, position)
                                          VALUES ($1, 'confirm', $2, 'confirm', 'admin', $3::jsonb, 1)""", made[name],
                                       "waiting" if name == "Zulu" else "running", json.dumps(plan))
        await self.ended(made["Mike"], plan, "confirm", "failed", 1)  # an ended run moves nothing up
        order = ["Yankee", "Zulu", "alpha", "bravo", "Mike"]
        self.assertEqual([c["name"] for c in await self.list()], order)
        pages = [[c["name"] for c in await self.list(2, offset)] for offset in (0, 2, 4)]
        self.assertEqual(pages, [order[:2], order[2:4], order[4:]])
        self.assertEqual(self.totals, {5})
        self.assertEqual([c["name"] for c in await self.list(search="l")], ["Zulu", "alpha"])


class StagedPretendOrder(unittest.TestCase):
    """A staged pretend run shows each node's steps in the order a staged run takes them"""
    CLASSIC = ("precheck", "drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "wait_healthy", "update_check",
               "failback", "rebalance")
    STAGED = ["precheck", "stage_install", "drain", "maintenance_on", "restart", "maintenance_off", "resume", "wait_healthy", "update_check",
              "failback", "rebalance"]

    def view(self, steps: list, **run) -> dict:
        now = datetime.now(timezone.utc)
        row = {k: None for k in ("cluster_id", "cluster_name", "outcome", "reason", "started_by", "finished_at", "position", "current_step",
                                 "step_deadline", "stop_requested_at", "stop_requested_by", "stop_reason", "would_stop", "phase",
                                 "current_node_id", "confirmed_by", "stop_detail", "kill_at", "s2d", "guests")}
        events = [{"kind": "step", "position": 1, "step": s["step"], "detail": {k: v for k, v in s.items() if k != "step"}} for s in steps]
        return cr.detail_view({**row, "id": "r1", "mode": "pretend", "state": "finished", "started_at": now, "failed_nodes": 0,
                               "event_count": 0, "plan": [{"position": 1, "name": "NODE1", "reason": "first"}],
                               "settings": {"staged": True}, "events": events, **run})

    def names(self, view: dict) -> list:
        return [s["step"] for s in view["nodes"][0]["steps"]]

    def test_the_install_comes_first_and_the_checks_stay_as_they_are(self):
        steps = [step(s, checks=[{"id": f"{s}.check", "ok": True}], action=f"would {s}") for s in self.CLASSIC]
        shown = self.view(steps)
        self.assertEqual(self.names(shown), self.STAGED)
        self.assertEqual(sorted(c["id"] for s in shown["nodes"][0]["steps"] for c in s["checks"]), sorted(f"{s}.check" for s in self.CLASSIC))
        text = cr.as_text(shown)
        self.assertLess(text.index("[Install first (staged)]"), text.index("[Drain]"))
        # the usual pretend run and a confirmed run keep their order
        self.assertEqual(self.names(self.view(steps, settings={})), list(self.CLASSIC))
        self.assertEqual(self.names(self.view(steps, mode="confirm")), list(self.CLASSIC))
        self.assertEqual(self.names(self.view([])), [])

    def test_a_stop_after_the_installation_does_not_say_it_was_not_reached(self):
        def install(code):
            return step("install", "not_reached", reason="not reached: the run would stop at drain", action="x",
                        t={"action": {"c": code, "a": {}}, "reason": {"c": "plan.not_reached", "a": {}}})

        def shown(before: dict, code: str) -> dict:
            return next(s for s in self.view([*before, install(code)])["nodes"][0]["steps"] if s["step"] == "stage_install")
        drain_stops = [step("precheck"), step("drain", "would_stop")]
        for code, decision in (("install.line", "would_do"), ("install.none", "skip"), ("install.pending_unknown", "not_reached")):
            with self.subTest(code=code):
                found = shown(drain_stops, code)
                self.assertEqual(found["decision"], decision)
                self.assertEqual(found["reason"] is None and "reason" not in found["t"], decision != "not_reached")
        # the checks come before the installation in a staged run too
        self.assertEqual(shown([step("precheck", "would_stop"), step("drain", "not_reached")], "install.line")["decision"], "not_reached")
