"""A cluster run goes on only on proof, on a real TimescaleDB (TEST_DATABASE_URL): a storage
job that starts after the checks."""
import json
import os
import unittest

import cluster_run as cr
from tests.test_cluster_run_states_db import StepRunDb

DB = unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Dedicated test DB required")
BUSY = [{"id": "storage_jobs", "label": "No storage job", "value": "Optimize New", "expected": "none", "ok": False, "wait": True}]


def step_answer(run_id, step: str, result: str, checks: list) -> str:
    return json.dumps({"kind": "cluster_step_result", "runId": str(run_id), "step": step, "result": result, "reason": "not started",
                       "checks": checks, "manualContinue": [], "manualRollback": []})


@DB
class Proof(StepRunDb):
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


del StepRunDb
