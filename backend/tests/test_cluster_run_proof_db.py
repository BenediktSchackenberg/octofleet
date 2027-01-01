"""A cluster run goes on only on proof, on a real TimescaleDB (TEST_DATABASE_URL): a storage
job that starts after the checks, a click hours after them, an emptied node that waits for a window, a node clock that is off, an installation of
several that failed."""
import json
import os
import unittest
from datetime import datetime, timedelta, timezone

import cluster_run as cr
import cluster_run_steps as steps
import cluster_run_watch as watch
from tests.test_cluster_run_modes_db import ModeRunDb
from tests.test_cluster_run_states_db import preview
from tests.test_cluster_run_watch_db import answer, event

DB = unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Dedicated test DB required")
BUSY = [{"id": "storage_jobs", "label": "No storage job", "value": "Optimize New", "expected": "none", "ok": False, "wait": True}]


def step_answer(run_id, step: str, result: str, checks: list) -> str:
    return json.dumps({"kind": "cluster_step_result", "runId": str(run_id), "step": step, "result": result, "reason": "not started",
                       "checks": checks, "manualContinue": [], "manualRollback": []})


@DB
class Proof(ModeRunDb):
    async def test_a_storage_job_that_started_after_the_checks_is_waited_for(self):
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "execute", "drain", picked=True)
        await self.answer((await self.pending(run_id))["id"], step_answer(run_id, "drain", "refused", BUSY))
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"], run["current_step"]), ("running", "storage_wait", "drain"), (dict(run), await self.kinds(run_id)))
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_runs SET settings = settings || '{\"storageRetryAt\": \"2000-01-01T00:00:00+00:00\"}'::jsonb WHERE id = $1", run_id)
        await cr.upkeep_once(self.pool)
        await self.answer_next(run_id, plan)
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"]), ("waiting", "confirm"))  # new checks, so a new click
        self.assertFalse(cr._json(run["settings"]).get("storageWaitSince"))  # a later wait counts from its own start

    async def test_a_step_refused_for_anything_else_stops_the_run(self):
        for checks in ([], [{**BUSY[0], "wait": None}], BUSY + [{"id": "nodes_up", "label": "every node Up", "value": "N3 Down", "expected": "Up", "ok": False}]):
            with self.subTest(checks=[c["id"] for c in checks]):
                run_id, plan = await self.confirmed_run(2)
                await self.at(run_id, plan, "execute", "drain", picked=True)
                await self.answer((await self.pending(run_id))["id"], step_answer(run_id, "drain", "refused", checks))
                self.assertEqual((await self.row(run_id))["state"], "failed")

    async def test_a_failed_step_never_waits_for_the_storage(self):
        """failed: the step did something. Only "refused" says that nothing was done"""
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "execute", "drain", picked=True)
        await self.answer((await self.pending(run_id))["id"], step_answer(run_id, "drain", "failed", BUSY))
        self.assertEqual((await self.row(run_id))["state"], "failed")

    async def old_checks(self, run_id, minutes: int = 31) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_run_events SET at = at - make_interval(mins => $2) WHERE run_id = $1", run_id, minutes)

    async def test_a_click_long_after_the_checks_reads_the_node_again(self):
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "confirm", "restart")
        await self.old_checks(run_id)
        await self.click(run_id)
        run, job = await self.row(run_id), await self.pending(run_id)
        self.assertEqual((run["phase"], job["type"], job["step"]), ("preview", cr.PRETEND_JOB, "restart"))
        await self.answer_next(run_id, plan)
        run, job = await self.row(run_id), await self.pending(run_id)
        self.assertEqual((run["phase"], job["type"], job["step"]), ("execute", steps.STEP_JOB, "restart"))  # the click counts: no second one

    async def test_a_click_does_not_count_for_something_else(self):
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "confirm", "drain")
        await self.old_checks(run_id)
        await self.click(run_id)
        job = await self.pending(run_id)
        await self.picked_up(job["id"])
        other = preview(str(run_id), plan[0]["name"], "drain").replace("would drain", "would move five roles off")
        await self.answer(job["id"], other)
        self.assertEqual((await self.row(run_id))["phase"], "confirm")
        await self.click(run_id)  # fresh checks now
        self.assertEqual((await self.row(run_id))["phase"], "execute")

    async def test_a_late_click_does_not_outlive_a_kill_switch(self):
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "confirm", "drain")
        await self.old_checks(run_id)
        await self.click(run_id)
        cluster = (await self.row(run_id))["cluster_id"]
        await self.kill(cluster)
        await cr.upkeep_once(self.pool)
        job = next((j for j in await self.jobs(run_id) if j["status"] in ("pending", "running")), None)
        if job:
            await self.answer_next(run_id, plan)
        self.assertEqual((await self.row(run_id))["phase"], "held")
        await self.kill(cluster, on=False)
        await self.let_go_on(run_id)
        await self.answer_next(run_id, plan)
        self.assertEqual((await self.row(run_id))["phase"], "confirm")
        self.assertEqual([j for j in await self.jobs(run_id) if j["type"] == steps.STEP_JOB], [])

    async def test_a_stop_after_a_late_click_is_kept(self):
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "confirm", "drain")
        await self.old_checks(run_id)
        await self.click(run_id)
        job = await self.pending(run_id)
        await self.picked_up(job["id"])
        await self.stop(run_id)
        await self.answer(job["id"], preview(str(run_id), plan[0]["name"], "drain"))
        self.assertEqual((await self.row(run_id))["state"], "stopped")
        self.assertEqual([j for j in await self.jobs(run_id) if j["type"] == steps.STEP_JOB], [])

    async def test_an_emptied_node_that_waits_for_a_window_sends_an_alert(self):
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "confirm", "restart")
        await self.window(plan[0]["nodeId"], open_now=False)
        await self.click(run_id)
        for _ in range(3):
            await cr.upkeep_once(self.pool)
        self.assertEqual((await self.row(run_id))["phase"], "window")
        messages = await self.alert_messages(run_id)
        self.assertEqual(len(messages), 1, messages)  # one, not one per round
        self.assertIn("waits for a maintenance window before restart", messages[0])
        self.assertIn(f"{plan[0]['name']} is emptied", messages[0])
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_runs SET wait_alert_at = wait_alert_at - interval '25 hours' WHERE id = $1", run_id)
        await cr.upkeep_once(self.pool)
        self.assertEqual(len(await self.alert_messages(run_id)), 2)

    async def test_no_alert_while_no_node_is_emptied(self):
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "confirm", "drain")
        await self.window(plan[0]["nodeId"], open_now=False)
        await self.click(run_id)
        await cr.upkeep_once(self.pool)
        self.assertEqual((await self.row(run_id))["phase"], "window")
        self.assertEqual(await self.alert_messages(run_id), [])

    async def test_what_did_install_is_checked_after_the_restart(self):
        self.skipped.pop("install")
        self.restart_pending = False
        run_id, plan = await self.confirmed_run(2, settings={"maxFailedNodes": 1})
        node = plan[0]["nodeId"]
        good, bad = await self.install_job(node), await self.install_job(node, "KB5050002")
        await self.at(run_id, plan, "confirm", "install")
        await self.click(run_id)
        for instance in (good, bad):
            await self.picked_up(instance)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE job_instances SET status = 'success', completed_at = NOW() WHERE id = $1::uuid", good)
            await conn.execute("INSERT INTO patch_install_outcomes (node_id, instance_id, kb_id, outcome) VALUES ($1::uuid, $2::uuid, 'KB5050001', 'installed')", node, good)
        await self.install_done(bad, node, "failed", "KB5050002")
        run = await self.row(run_id)
        self.assertEqual((run["state"] in cr.ACTIVE_STATES, run["current_step"]), (True, "restart"), run["reason"])
        self.assertEqual(cr._json(run["settings"])["installed"], {plan[0]["name"]: ["KB5050001"]})

    async def lost_quorum(self, clock: timedelta, happened: timedelta):
        """A node whose clock is off by `clock` tells of a lost quorum `happened` after the run's start (real time); its state after"""
        run_id, plan = await self.confirmed_run(3)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE nodes SET last_seen = NOW(), agent_capabilities = '{cluster_events}' WHERE id = ANY($1::uuid[])", [n["nodeId"] for n in plan])
            await conn.execute("DELETE FROM cluster_run_node_events WHERE run_id = $1", run_id)
            await conn.execute("UPDATE cluster_runs SET started_at = NOW() - interval '1 hour' WHERE id = $1", run_id)
            await watch.ask_watch(conn, await self.row(run_id, conn))
            asked = {r["node"]: str(r["instance_id"]) for r in await conn.fetch("SELECT node, instance_id FROM cluster_run_node_events WHERE run_id = $1", run_id)}
            started = await conn.fetchval("SELECT started_at FROM cluster_runs WHERE id = $1", run_id)
        instance = asked.pop(plan[2]["name"])
        for other in asked.values():
            await self.picked_up(other)
            await self.answer(other, answer([], readAt=datetime.now(timezone.utc).isoformat()))
        await self.picked_up(instance)
        read = datetime.now(timezone.utc) + clock
        await self.answer(instance, answer([event(1177, started + happened + clock)], readAt=read.isoformat()))
        for _ in range(3):
            run = await self.row(run_id)
            if run["state"] not in cr.ACTIVE_STATES or run["phase"] not in ("preview", "confirm"):
                break
            await (self.click(run_id) if run["phase"] == "confirm" else self.answer_next(run_id, plan))
        state = (await self.row(run_id))["state"]
        return "goes on" if state in cr.ACTIVE_STATES else state

    async def pending(self, run_id) -> dict:
        """The run's own open job: not the questions for events"""
        current = str((await self.row(run_id))["current_instance"])
        return next(j for j in await self.jobs(run_id) if j["id"] == current)

    async def test_a_node_whose_clock_is_off(self):
        for clock, happened, state in ((timedelta(minutes=-4), timedelta(minutes=2), "failed"), (timedelta(minutes=4), timedelta(minutes=2), "failed"),
                                       (timedelta(minutes=4), timedelta(minutes=-2), "goes on"), (timedelta(0), timedelta(minutes=-2), "goes on"),
                                       (timedelta(0), timedelta(minutes=2), "failed")):
            with self.subTest(clock=str(clock), happened=str(happened)):
                self.assertEqual(await self.lost_quorum(clock, happened), state)


del ModeRunDb
