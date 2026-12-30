"""C8-17: cancelling installations (job_cancel) on a real TimescaleDB - the cluster run's install step and the hand-out.

What happened on the lab: a patch deployment was cancelled and its queued/running runs stayed open. Here: a run the
cluster run's install step released and that is then cancelled stops the run with the reason - never retried (a retry
put it back to pending, i.e. handed the cancelled installation out again); a running one gets its cancel requested, the
run waits for the agent (never forever: the step's time limit), and the agent's cancelled result - or an older agent's
finished one - stops the run. A cancelled run is never handed out, also when the cancel comes after the poll read it.
"""
import json
import unittest
from unittest import mock

import job_cancel
import main
import tests.test_cluster_run_states_db as states
from routers import jobs as jobs_router

cr = states.cr


class CancelReleasedInstall(states.ConfirmedRunStates):
    async def released(self, settings=None):
        """A confirmed run at node 1's install step with one installation let through"""
        self.skipped.pop("install", None)
        self.restart_pending = False
        run_id, plan = await self.confirmed_run(2, settings=settings)
        install = await self.install_job(plan[0]["nodeId"])
        await self.at(run_id, plan, "confirm", "install")
        await self.click(run_id)
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"], [str(i) for i in run["install_instances"]]), ("running", "execute", [install]))
        return run_id, plan, install

    async def cancel(self, ids, by="alice", reason="wrong update"):
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                return await job_cancel.cancel(conn, ids, by, reason)

    async def status(self, instance_id):
        async with self.pool.acquire() as conn:
            return await conn.fetchrow("SELECT status, cancel_requested_at, cancel_requested_by, cancel_reason "
                                       "FROM job_instances WHERE id = $1::uuid", instance_id)

    async def test_a_released_install_cancelled_before_the_agent_took_it_stops_the_run_never_retried(self):
        # retries allowed: before C8-17 the cancelled installation counted as failed and went back to pending
        run_id, plan, install = await self.released(settings={"maxRetriesPerNode": 2, "maxFailedNodes": 1})
        done = await self.cancel([install])
        self.assertEqual(done["cancelled"], [install])
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["outcome"]), ("stopped", "stopped"), run["reason"])
        self.assertIn("cancelled by alice: wrong update", run["reason"])
        self.assertIn(plan[0]["name"], run["reason"])
        for _ in range(3):
            await cr.upkeep_once(self.pool)
        row = await self.status(install)
        self.assertEqual((row["status"], row["cancel_requested_by"], row["cancel_reason"]), ("cancelled", "alice", "wrong update"))
        self.assertNotIn("restart", [j["step"] for j in await self.jobs(run_id)])
        # the agent's poll never gets it
        async with self.pool.acquire() as conn:
            self.assertIsNone(await conn.fetchval(main.HAND_OUT_SQL, install))

    async def test_a_running_released_install_waits_for_the_agent_then_stops_the_run(self):
        for agent_says, expected in (({"cancelled": True, "success": False}, "cancelled"), ({"success": True}, "success")):
            with self.subTest(agent=agent_says):
                run_id, plan, install = await self.released(settings={"maxRetriesPerNode": 2})
                self.assertEqual(await self.picked_up(install), "running")
                done = await self.cancel([install])
                self.assertEqual(done["requested"], [install])
                # still installing: the run waits (the cluster's gate keeps counting it), the run is not stopped yet
                await cr.upkeep_once(self.pool)
                run = await self.row(run_id)
                self.assertEqual((run["state"], (await self.status(install))["status"]), ("running", "running"))
                # a second cancel changes nothing
                again = await self.cancel([install], by="bob")
                self.assertEqual((again["requested"], again["already"]), ([], [install]))
                self.assertEqual((await self.status(install))["cancel_requested_by"], "alice")
                # the agent's result: stopped before its next update (cancelled) or an older agent that finished
                await jobs_router.submit_job_result(install, {"exitCode": 0, "stdout": json.dumps({"installed": []}), **agent_says},
                                                    db=self.pool)
                self.assertEqual((await self.status(install))["status"], expected)
                run = await self.row(run_id)
                self.assertEqual((run["state"], run["outcome"]), ("stopped", "stopped"), run["reason"])
                self.assertIn("cancelled by alice", run["reason"])
                self.assertNotIn("restart", [j["step"] for j in await self.jobs(run_id)])
                async with self.pool.acquire() as conn:
                    logs = [r["message"] for r in await conn.fetch(
                        "SELECT message FROM job_logs WHERE instance_id = $1::uuid ORDER BY id", install)]
                self.assertTrue(any(m.startswith("Cancel requested by alice") for m in logs), logs)

    async def test_a_cancel_the_agent_never_answers_ends_at_the_steps_time_limit(self):
        run_id, plan, install = await self.released()
        await self.picked_up(install)
        await self.cancel([install])
        await self.expire(run_id)
        await cr.upkeep_once(self.pool)
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["outcome"]), ("failed", "failed"), run["reason"])
        self.assertIn("did not finish within", run["reason"])

    async def test_a_cancelled_run_is_never_handed_out_after_the_poll_read_it(self):
        _, plan = await self.cluster(1)
        async with self.pool.acquire() as conn:
            job_id = await conn.fetchval("""
                INSERT INTO jobs (name, target_type, target_id, command_type, command_data, created_by)
                VALUES ('Get-Date', 'device', $1::uuid, 'powershell', '{"script": "Get-Date"}'::jsonb, 'admin') RETURNING id
            """, plan[0]["nodeId"])
            script = str(await conn.fetchval("""
                INSERT INTO job_instances (job_id, node_id, status, queued_at) VALUES ($1, $2, 'pending', NOW()) RETURNING id
            """, job_id, plan[0]["nodeId"]))

        async def cancelled_meanwhile(*_args, **_kw):
            # the poll has read the run as pending; the cancel (another request) commits before the poll hands it out
            await self.cancel([script])
            return None

        with mock.patch.object(main.cluster_window, "run_node_hold", side_effect=cancelled_meanwhile):
            answer = await main.get_pending_jobs(plan[0]["name"], db=self.pool)
        self.assertEqual(answer["jobs"], [])
        self.assertEqual((await self.status(script))["status"], "cancelled")
        # the next poll does not get it either
        self.assertEqual((await main.get_pending_jobs(plan[0]["name"], db=self.pool))["jobs"], [])

    async def test_finished_runs_stay_as_they_are(self):
        _, plan = await self.cluster(1)
        install = await self.install_job(plan[0]["nodeId"])
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE job_instances SET status = 'success', completed_at = NOW() WHERE id = $1::uuid", install)
        done = await self.cancel([install])
        self.assertEqual((done["cancelled"], done["requested"], done["finished"]), ([], [], {install: "success"}))
        self.assertEqual((await self.status(install))["status"], "success")


# only this file's tests (the run's own state tests run in their file)
for _name in [n for n in dir(states.ConfirmedRunStates) if n.startswith("test_")]:
    setattr(CancelReleasedInstall, _name, None)


if __name__ == "__main__":
    unittest.main()
