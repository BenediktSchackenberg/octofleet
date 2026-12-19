"""The run's state machine (docs/CLUSTER-RUNS.md, "Run states") on a real TimescaleDB (TEST_DATABASE_URL must permit
CREATE DATABASE): every state and transition of a pretend run with what ends it - the node's answer, a stop, the time
limit, a result sent twice or late, the server's crash while it took a result up. Each walk counts the
jobs a node got: a node is never handed a job twice, and nothing is handed out after a run ended.

Agents simulated: the job result goes through the route the agent calls (routers/jobs.submit_job_result); the agent's
"start" is the endpoint's own UPDATE (main.start_job_instance)."""
import json
import os
import unittest
import uuid
from pathlib import Path

import asyncpg

import cluster_run as cr
import cluster_window
import job_failures
import job_types
import update_settings
from app.db import group_tree, group_usage
from routers import inventory
from routers import jobs as jobs_router
from routers import patches


def report(run_id: str, node: str, stop_step=None) -> str:
    """A node's pretend report as the agent prints it (the last line of its output)"""
    body = {"kind": "cluster_run_report", "runId": run_id, "node": node, "readAt": "2026-12-19T09:00:00Z", "readMs": 40,
            "local": {"hyperV": False},  # no Hyper-V anywhere: no capacity to check (unknown would stop at the drain)
            "steps": [{"step": "drain", "decision": "would_do", "action": f"would drain {node}", "checks": []}]}
    if stop_step:
        body.update(stopStep=stop_step, stopReason="a check failed")
    return "=== CLUSTER ===\n" + json.dumps(body)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class RunDb(unittest.IsolatedAsyncioTestCase):
    """One database per test; a cluster of two (or more) nodes with agents; runs made as cluster_run.start makes them"""

    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "crun_states_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=4)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        # in main's order: what a run reads (approved updates, update settings, the inventory) and its own tables
        await job_types.ensure_schema(self.pool)  # the cluster jobs' types
        await job_failures.ensure_schema(self.pool)
        await group_usage.ensure_schema(self.pool)
        await group_tree.ensure_schema(self.pool)
        await update_settings.ensure_schema(self.pool)
        await patches.ensure_schema(self.pool)
        await inventory.ensure_schema(self.pool)
        await cr.ensure_schema(self.pool)
        await cluster_window.ensure_schema(self.pool)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def cluster(self, nodes: int = 2) -> tuple:
        """(cluster id, plan): the nodes in the run's order, as start() keeps them"""
        cid = uuid.uuid4()
        tag = cid.hex[:6]
        names = [f"n{i}-{tag}" for i in range(1, nodes + 1)]
        parts = {"nodes": {"ok": True, "items": [{"name": n, "state": 0, "stateName": "Up"} for n in names]}}
        plan = []
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO failover_clusters (id, name, fqdn, id_source, s2d, parts, reported_at)
                VALUES ($1, $2, NULL, 'wmi', false, $3::jsonb, NOW())
            """, cid, f"CLU-{tag}", json.dumps(parts))
            for i, name in enumerate(names, 1):
                node_id = await conn.fetchval("""
                    INSERT INTO nodes (node_id, hostname, os_name) VALUES ($1, $1, 'Microsoft Windows Server 2025 Datacenter')
                    RETURNING id
                """, name)
                await conn.execute("""
                    INSERT INTO failover_cluster_nodes (node_id, cluster_id, local) VALUES ($1, $2, '{"hyperV": false}'::jsonb)
                """, node_id, cid)
                plan.append({"position": i, "name": name, "nodeId": str(node_id)})
        return cid, plan

    async def pretend_run(self, nodes: int = 2):
        """A pretend run as start() leaves it: running, at node 1, its job handed out"""
        cid, plan = await self.cluster(nodes)
        run_id = uuid.uuid4()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("""
                    INSERT INTO cluster_runs (id, cluster_id, cluster_name, mode, state, started_by, plan, settings, position)
                    VALUES ($1, $2, 'CLU', 'pretend', 'running', 'admin', $3::jsonb, '{}'::jsonb, 1)
                """, run_id, cid, json.dumps(plan))
                await cr.dispatch(conn, await self.row(run_id, conn))
        return run_id, plan

    async def row(self, run_id, conn=None):
        if conn is not None:
            return await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run_id)
        async with self.pool.acquire() as c:
            return await c.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run_id)

    async def jobs(self, run_id) -> list:
        """Every job the run handed out: (node position, job type, step, status), oldest first"""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT ji.id, ji.status, j.command_type, j.command_data FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
                 WHERE j.command_data->>'runId' = $1 OR j.command_data->>'clusterRunId' = $1 ORDER BY ji.queued_at, j.created_at
            """, str(run_id))
        out = []
        for r in rows:
            data = cr._json(r["command_data"]) or {}
            out.append({"id": str(r["id"]), "status": r["status"], "type": r["command_type"], "position": data.get("position"),
                        "node": data.get("node"), "step": data.get("step") or data.get("from") or data.get("clusterRunStep")})
        return out

    async def pending(self, run_id) -> dict:
        found = [j for j in await self.jobs(run_id) if j["status"] in ("pending", "queued", "running")]
        self.assertEqual(len(found), 1, found)
        return found[0]

    async def picked_up(self, instance_id: str) -> str:
        """The agent's start (main.start_job_instance): the status it answers - "cancelled" means it skips the job"""
        async with self.pool.acquire() as conn:
            return await conn.fetchval("""
                UPDATE job_instances SET status = CASE WHEN status IN ('pending', 'queued') THEN 'running' ELSE status END,
                       started_at = CASE WHEN status IN ('pending', 'queued') THEN NOW() ELSE started_at END, updated_at = NOW()
                 WHERE id = $1::uuid RETURNING status
            """, instance_id)

    async def answer(self, instance_id: str, stdout: str, success: bool = True) -> None:
        """The agent's result, through the route it posts to"""
        await jobs_router.submit_job_result(instance_id, {"success": success, "exitCode": 0 if success else 1, "stdout": stdout,
                                                          "stderr": ""}, db=self.pool)

    async def stop(self, run_id, reason=None) -> dict:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                return await cr.request_stop(conn, run_id, "admin", None, None, reason)

    async def expire(self, run_id) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_runs SET step_deadline = NOW() - interval '1 second' WHERE id = $1", run_id)

    async def kinds(self, run_id) -> list:
        async with self.pool.acquire() as conn:
            return [(r["kind"], r["result"]) for r in await conn.fetch(
                "SELECT kind, result FROM cluster_run_events WHERE run_id = $1 ORDER BY id", run_id)]

    def once_per_node(self, jobs: list, job_type: str) -> None:
        """Never a job twice: each (node, step) once"""
        seen = [(j["position"], j["step"]) for j in jobs if j["type"] == job_type]
        self.assertEqual(len(seen), len(set(seen)), jobs)


class PretendRunStates(RunDb):
    async def test_running_node_by_node_to_the_end_each_node_once(self):
        run_id, plan = await self.pretend_run(3)
        for position in (1, 2, 3):
            run = await self.row(run_id)
            self.assertEqual((run["state"], run["position"], run["current_step"]), ("running", position, "evaluate"))
            self.assertIsNotNone(run["step_deadline"])
            job = await self.pending(run_id)
            self.assertEqual((job["position"], job["type"]), (position, cr.PRETEND_JOB))
            self.assertEqual(await self.picked_up(job["id"]), "running")
            await self.answer(job["id"], report(str(run_id), plan[position - 1]["name"]))
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["outcome"], run["current_instance"]), ("finished", "would_complete", run["current_instance"]))
        self.assertIsNotNone(run["finished_at"])
        jobs = await self.jobs(run_id)
        self.assertEqual([j["position"] for j in jobs], [1, 2, 3])
        self.once_per_node(jobs, cr.PRETEND_JOB)

    async def test_a_result_sent_twice_or_late_moves_the_run_once(self):
        """The agent sends again while the server does not answer: the second result finds no run waiting for it"""
        run_id, plan = await self.pretend_run(2)
        first = await self.pending(run_id)
        await self.picked_up(first["id"])
        await self.answer(first["id"], report(str(run_id), plan[0]["name"]))
        before = await self.row(run_id)
        await self.answer(first["id"], report(str(run_id), plan[0]["name"]))
        after = await self.row(run_id)
        self.assertEqual((after["position"], after["current_instance"], after["state"]),
                         (before["position"], before["current_instance"], "running"))
        self.assertEqual([j["position"] for j in await self.jobs(run_id)], [1, 2])
        self.assertEqual([k for k in await self.kinds(run_id) if k[0] == "report"], [("report", "would_complete")])

    async def test_the_servers_crash_while_it_took_a_result_up_leaves_the_run_as_it_was(self):
        """The result's processing is one transaction: a crash in it leaves the run where it was (the job's own status is
        stored first); the agent's next try moves it on - once"""
        run_id, plan = await self.pretend_run(2)
        first = await self.pending(run_id)
        await self.picked_up(first["id"])

        class Crash(Exception):
            pass

        with self.assertRaises(Crash):
            async with self.pool.acquire() as conn:
                async with conn.transaction():
                    await cr.on_job_result(conn, first["id"], True, report(str(run_id), plan[0]["name"]), None)
                    raise Crash()
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["position"], str(run["current_instance"])), ("running", 1, first["id"]))
        self.assertEqual(len(await self.jobs(run_id)), 1)
        self.assertEqual(await self.kinds(run_id), [("dispatch", "handed_out")])
        await self.answer(first["id"], report(str(run_id), plan[0]["name"]))
        self.assertEqual((await self.row(run_id))["position"], 2)
        self.assertEqual([j["position"] for j in await self.jobs(run_id)], [1, 2])

    async def test_a_stop_before_the_node_picked_its_job_up_ends_the_run_at_once(self):
        run_id, plan = await self.pretend_run(2)
        job = await self.pending(run_id)
        self.assertEqual((await self.stop(run_id, "window ends"))["outcome"], "stopped")
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["outcome"]), ("stopped", "stopped"))
        self.assertIn("window ends", run["reason"])
        # the agent asks to start it: cancelled - it skips the job; an older agent's result changes nothing
        self.assertEqual(await self.picked_up(job["id"]), "cancelled")
        await self.answer(job["id"], report(str(run_id), plan[0]["name"]))
        self.assertEqual((await self.row(run_id))["state"], "stopped")
        self.assertEqual(len(await self.jobs(run_id)), 1)

    async def test_a_stop_while_the_node_is_read_ends_after_it(self):
        run_id, plan = await self.pretend_run(2)
        job = await self.pending(run_id)
        await self.picked_up(job["id"])
        self.assertEqual((await self.stop(run_id, "first"))["outcome"], "stopping after the current node")
        self.assertEqual((await self.row(run_id))["state"], "stopping")
        # a second stop changes nothing (the first one's time, user and reason stay)
        asked = (await self.row(run_id))["stop_requested_at"]
        await self.stop(run_id, "again")
        self.assertEqual(((await self.row(run_id))["stop_reason"], (await self.row(run_id))["stop_requested_at"]), ("first", asked))
        await self.answer(job["id"], report(str(run_id), plan[0]["name"]))
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["outcome"]), ("stopped", "stopped"))
        self.assertEqual(len(await self.jobs(run_id)), 1)  # node 2 never got its job

    async def test_no_answer_in_time_fails_the_run_and_a_late_answer_changes_nothing(self):
        for picked in (False, True):
            with self.subTest(picked_up=picked):
                run_id, plan = await self.pretend_run(2)
                job = await self.pending(run_id)
                if picked:
                    await self.picked_up(job["id"])
                await self.expire(run_id)
                await cr.upkeep_once(self.pool)
                run = await self.row(run_id)
                self.assertEqual((run["state"], run["outcome"]), ("failed", "failed"))
                status = (await self.jobs(run_id))[0]["status"]
                # a job not started is cancelled (the agent skips it); a started one is the node's: it ends by itself
                self.assertEqual(status, "running" if picked else "cancelled")
                await self.answer(job["id"], report(str(run_id), plan[0]["name"]))
                self.assertEqual((await self.row(run_id))["state"], "failed")
                self.assertEqual(len(await self.jobs(run_id)), 1)

    async def test_a_failed_or_unreadable_answer_fails_the_run(self):
        for stdout, success in (("not a report", True), (report("x", "y"), False)):
            with self.subTest(stdout=stdout[:12], success=success):
                run_id, plan = await self.pretend_run(2)
                job = await self.pending(run_id)
                await self.picked_up(job["id"])
                await self.answer(job["id"], stdout if stdout == "not a report" else report(str(run_id), plan[0]["name"]), success)
                run = await self.row(run_id)
                self.assertEqual((run["state"], run["outcome"]), ("failed", "failed"))
                self.assertEqual(len(await self.jobs(run_id)), 1)

    async def test_a_node_that_would_stop_is_reported_and_the_run_goes_on(self):
        run_id, plan = await self.pretend_run(2)
        for position, stop in ((1, "drain"), (2, None)):
            job = await self.pending(run_id)
            await self.picked_up(job["id"])
            await self.answer(job["id"], report(str(run_id), plan[position - 1]["name"], stop))
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["outcome"]), ("finished", "would_stop"))
        self.assertEqual([w["node"] for w in cr._json(run["would_stop"])], [plan[0]["name"]])

    async def test_the_end_states_are_final(self):
        """finished, stopped, failed: a stop, the upkeep (even with a deadline past) and a late result change nothing"""
        run_id, plan = await self.pretend_run(1)
        job = await self.pending(run_id)
        await self.picked_up(job["id"])
        await self.answer(job["id"], report(str(run_id), plan[0]["name"]))
        done = await self.row(run_id)
        self.assertEqual(done["state"], "finished")
        self.assertEqual((await self.stop(run_id))["outcome"], "not active (finished)")
        await self.expire(run_id)
        await cr.upkeep_once(self.pool)
        await self.answer(job["id"], report(str(run_id), plan[0]["name"]))
        after = await self.row(run_id)
        self.assertEqual({k: after[k] for k in ("state", "outcome", "reason", "finished_at", "stop_requested_at")},
                         {k: done[k] for k in ("state", "outcome", "reason", "finished_at", "stop_requested_at")})
        self.assertEqual(len(await self.jobs(run_id)), 1)

    async def test_one_active_run_per_cluster_and_the_mode_never_changes(self):
        run_id, _ = await self.pretend_run(2)
        run = await self.row(run_id)
        async with self.pool.acquire() as conn:
            with self.assertRaises(asyncpg.UniqueViolationError):
                await conn.execute("""
                    INSERT INTO cluster_runs (cluster_id, mode, state, started_by) VALUES ($1, 'pretend', 'running', 'x')
                """, run["cluster_id"])
            with self.assertRaises(asyncpg.RaiseError):
                await conn.execute("UPDATE cluster_runs SET mode = 'confirm' WHERE id = $1", run_id)


if __name__ == "__main__":
    unittest.main()
