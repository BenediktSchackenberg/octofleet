"""The status of every node of a run (cluster_run_nodes) on a real TimescaleDB: each status as the engine itself gets there,
in both parts of a staged run, on the run's page, the cluster's page and in the text - and runs that ended long ago."""
import json
import os
import re
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cluster_run as cr
import cluster_run_nodes as nodes
from tests.test_cluster_run_modes_db import ModeRunDb, StagedRun
from tests.test_cluster_run_states_db import step_result

LOCALES = Path(__file__).resolve().parents[2] / "frontend" / "src" / "locales"
T0 = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)


def at(minutes: float) -> str:
    return (T0 + timedelta(minutes=minutes)).isoformat()


def event(minutes: float, kind: str, step: str = None, result: str = None, position: int = 1, **more) -> dict:
    return {"kind": kind, "at": at(minutes), "position": position, "step": step, "result": result, **more}


def row(events: list, **values) -> dict:
    """A run's row with the columns the status reads"""
    plan = [{"position": i, "name": f"NODE{i}", "nodeId": str(uuid.UUID(int=i)), "reason": "-"} for i in (1, 2, 3)]
    return {"mode": "confirm", "state": "running", "phase": "execute", "position": 1, "current_step": "drain", "settings": {}, "plan": plan,
            "stop_detail": None, "reason": None, "reason_t": None, "finished_at": None, "step_started_at": None, "restart_at": None,
            "held_at": None, "switch_on": False, "node_events": events, **values}


def codes(found: dict) -> list:
    return [found["nodes"][p]["code"] for p in sorted(found["nodes"])]


class Status(unittest.TestCase):
    def test_the_wait_for_the_ok_after_a_hold_is_no_work(self):
        events = [event(0, "kill_switch", "drain", "held"), event(60, "continue", "drain", "continued"), event(3000, "dispatch", "drain"),
                  event(3010, "step_result", "failback", "done")]
        self.assertEqual([nodes._worked(events, staged) for staged in (True, False)], [10 * 60, 2950 * 60])

    def test_the_time_a_node_took_leaves_the_waits_out(self):
        events = [event(0, "dispatch", "drain"), event(2, "waiting", "drain"), event(62, "confirm", "drain"), event(70, "step_result", "drain", "done"),
                  event(70, "waiting", "install", "window"), event(370, "resume", "install"), event(380, "kill_switch", "install", "held"),
                  event(500, "continue", "install"), event(505, "step_result", "install", "done", updates=["KB1", "KB2"]),
                  event(510, "step_result", "failback", "done")]
        status = nodes.statuses(row(events, position=2))["nodes"][1]
        self.assertEqual((status["code"], status["seconds"], status["endedAt"]), ("done", (2 + 8 + 10 + 5 + 5) * 60, at(510)))
        self.assertEqual(nodes.status_text(status), f"Done (2 updates, ended {at(510)}, took 30 min)")

    def test_the_new_build_is_named_only_when_it_is_new(self):
        done = [event(0, "dispatch", "drain"), event(9, "step_result", "update_check", "done", build="26100.3000")]
        for before, build in (("26100.1000", "26100.3000"), ("26100.3000", None), (None, "26100.3000")):
            status = nodes.statuses(row(done, position=2, settings={"buildBefore": {"NODE1": before}}))["nodes"][1]
            self.assertEqual(status["build"], build, before)

    def test_a_restarting_node_says_so_until_it_answers(self):
        events = [event(0, "dispatch", "restart"), event(1, "step_result", "restart", "done")]
        for phase in ("boot_wait", "preview"):
            status = nodes.statuses(row(events, phase=phase, current_step="resume", restart_at=T0 + timedelta(minutes=1)))["nodes"][1]
            self.assertEqual((status["code"], status["step"], status["since"]), ("working", "restart", at(1)))
        back = [*events, event(5, "report"), event(6, "dispatch", "wait_healthy")]
        status = nodes.statuses(row(back, phase="preview", current_step="wait_healthy", restart_at=T0 + timedelta(minutes=1)))["nodes"][1]
        self.assertEqual((status["step"], status["phase"], status["since"]), ("wait_healthy", "preview", at(6)))

    def test_the_last_node_is_done_while_and_after_the_roles_move(self):
        events = [event(i, "step_result", "failback", "done", position=i) for i in (1, 2, 3)]
        found = nodes.statuses(row(events, position=3, current_step="rebalance"))
        self.assertEqual((codes(found), found["progress"]["done"]), (["done"] * 3, 3))
        events.append(event(9, "step_result", "rebalance", "failed", position=3, reason="no owner"))
        found = nodes.statuses(row(events, position=3, state="failed", current_step=None, stop_detail={"position": 3, "step": "rebalance"}))
        self.assertEqual((codes(found), found["nodes"][3]["endedAt"]), (["done"] * 3, at(3)))

    def staged_failure(self, *turn, step="failback") -> dict:
        """2026-12-25: a staged run whose first node restarted and failed only later"""
        ids = [str(uuid.UUID(int=i)) for i in (1, 2, 3)]
        stage = {"limit": 0, "nodes": {i: {"name": f"NODE{n}", "position": n, "state": "installed", "since": at(0), "endedAt": at(10), "updates": ["KB1"]}
                                       for n, i in enumerate(ids, 1)}}
        settings = {"staged": True, "stage": stage, "restartWait": {"started": True}, "installed": {f"NODE{n}": ["KB1"] for n in (1, 2, 3)}}
        events = [e for n in (1, 2, 3) for e in (event(10, "step_result", "install", "done", n), event(12, "stage_read", "stage_health_all", "ok", n))]
        return nodes.statuses(row(events + list(turn), settings=settings, state="failed", phase="execute", position=1, current_step=None,
                                  stop_detail={"position": 1, "step": step, "node": "NODE1"}, finished_at=T0 + timedelta(minutes=60)))

    def test_a_node_that_restarted_and_failed_later_is_counted_as_restarted(self):
        restarted = (event(20, "dispatch", "drain"), event(22, "step_result", "restart", "done"), event(27, "report"))
        found = self.staged_failure(*restarted, event(40, "step_result", "failback", "failed", reason="Migration failed"))
        self.assertEqual(found["nodes"][1]["code"], "failed")
        self.assertEqual(nodes.progress_text(found["progress"]), "1 of 3 nodes restarted, 1 failed")
        # it never answered after the restart: not known to have restarted
        found = self.staged_failure(*restarted[:2], step="maintenance_off")
        self.assertEqual(nodes.progress_text(found["progress"]), "0 of 3 nodes restarted, 1 failed")

    def test_the_end_of_an_installation_stays_its_end(self):
        """The health check and the read after it come later: they are not the installation"""
        found = self.staged_failure(event(20, "dispatch", "drain"))
        self.assertEqual((found["nodes"][2]["endedAt"], found["nodes"][2]["seconds"]), (at(10), 600))
        # one node after another (a run from before all nodes installed at the same time)
        one = [event(0, "install", "stage_install", "released"), event(9, "step_result", "install", "done", updates=["KB1"]),
               event(9, "dispatch", "stage_health"), event(12, "step_result", "stage_health", "done")]
        found = nodes.statuses(row(one, settings={"staged": True, "installed": {"NODE1": ["KB1"]}, "restartWait": {}}, state="waiting",
                                   phase="restart_ok", current_step="drain"))
        self.assertEqual(found["nodes"][1]["endedAt"], at(9))

    def test_old_and_broken_runs_open(self):
        old = {k: v for k, v in row([]).items() if k not in ("node_events", "switch_on", "held_at", "step_started_at", "restart_at", "reason_t")}
        for state in cr.STATES:
            for settings in ({}, {"staged": True}, {"staged": True, "installed": {"NODE1": ["KB1"]}}, None):
                for step, position in ((None, None), ("drain", 1), ("stage_install", 2)):
                    found = nodes.statuses({**old, "state": state, "settings": settings, "current_step": step, "position": position})
                    self.assertEqual(len(found["nodes"]), 3)
                    for status in found["nodes"].values():
                        self.assertTrue(nodes.status_text(status))
                    self.assertTrue(nodes.progress_text(found["progress"]))
        self.assertEqual(nodes.statuses({**old, "plan": "[]"})["nodes"], {})
        self.assertIsNone(nodes.statuses({**old, "mode": "pretend"}))

    def test_a_staged_run_from_before_the_ok_began_its_turns_with_the_first_drain(self):
        settings = {"staged": True, "installed": {"NODE1": ["KB1"], "NODE2": ["KB1"], "NODE3": ["KB1"]}}
        found = nodes.statuses(row([event(0, "step_result", "drain", "done")], settings=settings, current_step="restart"))
        self.assertEqual((codes(found), found["progress"]["part"]), (["working", "staged", "staged"], "restart"))

    @unittest.skipUnless(LOCALES.is_dir(), "backend/ alone")
    def test_the_text_uses_the_words_of_the_page(self):
        en = json.loads((LOCALES / "en.json").read_text(encoding="utf-8"))["clusterRuns"]["nodeStatus"]
        self.assertEqual(en["doing"], nodes.DOING)
        self.assertEqual({k: en[k] for k in nodes.TEXT}, nodes.TEXT)
        self.assertEqual((en["updates"]["one"], en["updates"]["other"]), nodes.UPDATES)
        for key, value in nodes.PROGRESS.items():
            self.assertEqual((en["progress"][key]["one"], en["progress"][key]["other"]) if isinstance(value, tuple) else en["progress"][key], value)
        for lang in ("de", "es"):
            other = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))["clusterRuns"]["nodeStatus"]
            self.assertEqual(set(other["doing"]), set(nodes.DOING))
            for key in nodes.TEXT:
                self.assertEqual(set(re.findall(r"\{\w+\}", other[key])), set(re.findall(r"\{\w+\}", nodes.TEXT[key])), (lang, key))


class Look:
    """What the two pages say of the run's nodes: always the same"""

    async def look(self, run_id) -> tuple:
        view = await self.view(run_id)
        async with self.pool.acquire() as conn:
            page = nodes.cluster_view(await conn.fetchrow(nodes.CLUSTER_SQL, uuid.UUID(view["clusterId"])))
        self.assertEqual(page["run"]["id"], str(run_id))
        self.assertEqual([n["status"] for n in page["nodes"]], [n["status"] for n in view["nodes"]])
        self.assertEqual(page["progress"], view["progress"])
        for n in view["plan"]:
            n.setdefault("reason", "-")  # these tests' plans have none
        text = cr.as_text(view)
        for n in view["nodes"]:
            self.assertIn(f"  {n['position']}. {n['name']}: {nodes.status_text(n['status'])}\n", text)
        self.assertIn(nodes.progress_text(view["progress"]), text)
        return [n["status"] for n in view["nodes"]], view["progress"]

    async def seen(self, run_id) -> list:
        return [s["code"] for s in (await self.look(run_id))[0]]


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Dedicated test DB required")
class ConfirmedRunNodes(Look, ModeRunDb):
    async def test_from_its_turn_to_done(self):
        run_id, plan = await self.confirmed_run(2)
        found, progress = await self.look(run_id)
        self.assertEqual([s["code"] for s in found], ["working", "waiting"])
        self.assertEqual((found[0]["step"], found[0]["phase"]), ("drain", "preview"))
        self.assertTrue(found[0]["since"])
        self.assertEqual(progress, {"part": "turn", "count": 2, "done": 0, "nothing": 0, "failed": 0})
        await self.at(run_id, plan, "confirm", "drain")
        found, _ = await self.look(run_id)
        self.assertEqual((found[0]["code"], found[0]["step"], found[1]["code"]), ("waiting_for_you", "drain", "waiting"))
        self.assertTrue(found[0]["since"])
        await self.click(run_id)
        found, _ = await self.look(run_id)
        self.assertEqual((found[0]["code"], found[0]["step"], found[0]["phase"]), ("working", "drain", "execute"))
        await self.drive(run_id, plan, lambda r: r["phase"] == "boot_wait")
        self.assertEqual((await self.look(run_id))[0][0]["step"], "restart")
        await self.at(run_id, plan, "confirm", "drain", 2)
        found, progress = await self.look(run_id)
        self.assertEqual([s["code"] for s in found], ["done", "waiting_for_you"])
        self.assertTrue(found[0]["restarted"] and found[0]["nothingInstalled"] and found[0]["endedAt"])
        self.assertEqual(progress["done"], 1)
        await self.drive(run_id, plan)
        found, progress = await self.look(run_id)
        self.assertEqual(([s["code"] for s in found], progress["done"]), (["done", "done"], 2))

    async def test_a_window_and_a_kill_switch(self):
        run_id, plan = await self.confirmed_run(2, window=False)
        await self.drive(run_id, plan, lambda r: r["phase"] == "window")
        found, _ = await self.look(run_id)
        self.assertEqual((found[0]["code"], found[0]["step"], found[1]["code"]), ("window", "drain", "waiting"))
        cid = (await self.row(run_id))["cluster_id"]
        await self.kill(cid)
        self.assertEqual(await self.seen(run_id), ["on_hold", "waiting"])
        await self.kill(cid, False)
        found, _ = await self.look(run_id)
        self.assertEqual((found[0]["code"], found[0]["held"]), ("waiting_for_you", True))

    async def test_a_failed_step_and_a_stop(self):
        run_id, plan = await self.confirmed_run(3)
        await self.at(run_id, plan, "confirm", "drain", 2)
        await self.click(run_id)
        job = await self.pending(run_id)
        await self.picked_up(job["id"])
        await self.answer(job["id"], step_result(str(run_id), "drain", "failed"))
        found, progress = await self.look(run_id)
        self.assertEqual([s["code"] for s in found], ["done", "failed", "not_reached"])
        self.assertEqual((found[1]["step"], found[1]["reason"], progress["failed"]), ("drain", "drain: failed", 1))
        self.assertTrue(found[1]["endedAt"])

        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "confirm", "drain")
        await self.stop(run_id, "wrong day")
        found, _ = await self.look(run_id)
        self.assertEqual([s["code"] for s in found], ["stopped", "not_reached"])
        self.assertEqual(found[0]["step"], "drain")
        self.assertIn("wrong day", found[0]["reason"])

    async def test_an_untouched_node_has_nothing_to_do(self):
        run_id, plan = await self.confirmed_run(2)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                import cluster_run_steps
                run = await self.row(run_id, conn)
                await conn.execute("UPDATE job_instances SET status = 'cancelled' WHERE id = $1", run["current_instance"])
                await cluster_run_steps.untouched_node(conn, run, plan[0], "nothing waits", last="failback")
        found, progress = await self.look(run_id)
        self.assertEqual(([s["code"] for s in found], progress["nothing"], progress["done"]), (["nothing_to_do", "working"], 1, 0))

    async def test_a_failed_installation_with_which_the_run_goes_on(self):
        self.skipped.pop("install")
        self.restart_pending = False
        run_id, plan = await self.confirmed_run(2, settings={"maxFailedNodes": 1})
        instance = await self.install_job(plan[0]["nodeId"])
        await self.at(run_id, plan, "confirm", "install")
        await self.click(run_id)
        found, _ = await self.look(run_id)
        self.assertEqual((found[0]["code"], found[0]["step"]), ("working", "install"))
        await self.picked_up(instance)
        await self.install_done(instance, plan[0]["nodeId"], "failed")
        self.assertEqual((await self.look(run_id))[0][0]["code"], "working")  # its return steps still run
        self.restart_pending = True
        await self.drive(run_id, plan, lambda r: r["position"] == 2)
        found, progress = await self.look(run_id)
        self.assertEqual((found[0]["code"], found[0]["step"], found[0]["wentOn"], progress["failed"]), ("failed", "install", True, 1))
        self.assertTrue(found[0]["reason"])

    async def test_a_pretend_run_has_no_status_and_is_not_the_clusters_run(self):
        run_id, _ = await self.pretend_run()
        view = await self.view(run_id)
        self.assertIsNone(view["progress"])
        self.assertEqual([n["status"] for n in view["nodes"]], [None, None])
        for n in view["plan"]:
            n["reason"] = "-"
        self.assertNotIn("Status of the nodes", cr.as_text(view))
        async with self.pool.acquire() as conn:
            self.assertEqual(nodes.cluster_view(await conn.fetchrow(nodes.CLUSTER_SQL, uuid.UUID(view["clusterId"]))),
                             {"run": None, "progress": None, "nodes": []})

    async def test_nodes_renamed_or_deleted_since(self):
        run_id, plan = await self.confirmed_run(2)
        await self.drive(run_id, plan)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE nodes SET hostname = 'renamed' WHERE id = $1::uuid", plan[0]["nodeId"])
            await conn.execute("DELETE FROM nodes WHERE id = $1::uuid", plan[1]["nodeId"])
        self.assertEqual(await self.seen(run_id), ["done", "done"])


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Dedicated test DB required")
class StagedRunNodes(Look, StagedRun):
    async def test_both_parts(self):
        run_id, plan, _ = await self.staged_run()
        found, progress = await self.look(run_id)
        self.assertEqual([(s["code"], s.get("step")) for s in found], [("waiting_for_you", "stage_install"), ("waiting", None)])
        self.assertEqual((progress["part"], progress["done"]), ("install", 0))
        await self.click(run_id)
        found, _ = await self.look(run_id)
        self.assertEqual((found[0]["code"], found[0]["step"], found[0]["phase"]), ("working", "stage_install", "execute"))
        await self.until(run_id, plan, lambda r: r["current_step"] == "stage_health")
        self.assertEqual((await self.look(run_id))[0][0]["step"], "stage_health")
        await self.until(run_id, plan, lambda r: r["position"] == 2)
        found, progress = await self.look(run_id)
        # installed is not done: its restart comes later
        self.assertEqual((found[0]["code"], found[0]["updates"], found[1]["code"]), ("staged", ["KB5050001"], "waiting_for_you"))
        self.assertTrue(found[0]["endedAt"] and found[0]["seconds"] is not None)
        self.assertEqual((progress["part"], progress["done"]), ("install", 1))
        await self.until(run_id, plan, lambda r: r["phase"] == "restart_ok")
        found, progress = await self.look(run_id)
        self.assertEqual(([s["code"] for s in found], progress["part"], progress["done"]), (["staged", "staged"], "install", 2))
        await self.ok(run_id)
        self.assertEqual(await self.seen(run_id), ["staged", "staged"])  # the checks before the first restart
        await self.until(run_id, plan, lambda r: r["phase"] == "confirm")
        found, progress = await self.look(run_id)
        self.assertEqual(([s["code"] for s in found], progress["part"], progress["done"]), (["waiting_for_you", "staged"], "restart", 0))
        self.assertEqual((found[0]["step"], found[0]["updates"]), ("drain", ["KB5050001"]))
        await self.until(run_id, plan, lambda r: r["position"] == 2)
        found, progress = await self.look(run_id)
        self.assertEqual((found[0]["code"], found[0]["updates"], found[0]["restarted"], progress["done"]), ("done", ["KB5050001"], True, 1))
        self.assertNotEqual(found[1]["code"], "done")
        run = await self.until(run_id, plan, lambda r: False)
        self.assertEqual(run["outcome"], "completed", run["reason"])
        found, progress = await self.look(run_id)
        self.assertEqual(([s["code"] for s in found], progress["done"]), (["done", "done"], 2))

    async def test_stopped_before_the_restarts(self):
        run_id, _, _ = await self.installed()
        await self.stop(run_id, "not today")
        found, progress = await self.look(run_id)
        self.assertEqual([(s["code"], s["ended"]) for s in found], [("staged", True)] * 2)
        self.assertEqual((progress["part"], progress["done"]), ("install", 2))

    async def test_stopped_in_the_first_part(self):
        run_id, plan, _ = await self.staged_run(nodes=3)
        await self.until(run_id, plan, lambda r: r["position"] == 2 and r["phase"] == "confirm")
        await self.stop(run_id, "not today")
        self.assertEqual(await self.seen(run_id), ["staged", "stopped", "not_reached"])

    async def test_held_before_the_restarts(self):
        run_id, _, cid = await self.installed()
        await self.kill(cid)
        self.assertEqual(await self.seen(run_id), ["staged", "staged"])

    async def test_a_node_whose_installation_failed_is_skipped(self):
        run_id, plan, _ = await self.staged_run(stagedOnFail="skip_node", maxFailedNodes=1)
        await self.click(run_id)
        first = plan[0]
        await self.picked_up(self.installs[first["name"]])
        await self.install_done(self.installs[first["name"]], first["nodeId"], "failed")
        await self.until(run_id, plan, lambda r: r["position"] == 2)  # after its health check
        found, progress = await self.look(run_id)
        self.assertEqual((found[0]["code"], found[0]["step"], progress["failed"]), ("skipped", "install", 1))
        self.assertTrue(found[0]["reason"])
        await self.until(run_id, plan, lambda r: r["phase"] == "restart_ok")
        await self.ok(run_id)
        await self.until(run_id, plan, lambda r: False)
        self.assertEqual(await self.seen(run_id), ["skipped", "done"])


# the staged engine's own tests run in test_cluster_run_modes_db: only this class's here
for name in [n for n in dir(StagedRun) if n.startswith("test_")]:
    if name not in StagedRunNodes.__dict__:
        setattr(StagedRunNodes, name, None)
del StagedRun
