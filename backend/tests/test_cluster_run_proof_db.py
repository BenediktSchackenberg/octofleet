"""A cluster run goes on only on proof, on a real TimescaleDB (TEST_DATABASE_URL): a storage
job that starts after the checks, an emptied node that waits for a window, an installation of
several that failed."""
import json
import os
import unittest

import cluster_run as cr
from tests.test_cluster_run_modes_db import ModeRunDb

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


del ModeRunDb
