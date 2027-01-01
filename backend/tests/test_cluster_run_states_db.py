"""The run's state machine (docs/cluster-runs/how-it-works.md, "Run states"; the kill switch: test_cluster_run_modes_db) on a real TimescaleDB (TEST_DATABASE_URL must permit
CREATE DATABASE): every state and transition of a pretend, a confirmed and an automatic run with what ends it - the node's
answer, a click, a stop, a kill switch, the time limit, a result or a click sent twice or late, the server's crash
while it took a result up, the server away. Each walk counts the jobs a node got: a step is never handed out twice,
and nothing is handed out after a run ended.

Agents simulated: the job result goes through the route the agent calls (routers/jobs.submit_job_result); the agent's
"start" is the endpoint's own UPDATE (main.start_job_instance)."""
import asyncio
import json
import os
import re
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import asyncpg

import cluster_run as cr
import cluster_run_auto
import cluster_run_logs
import cluster_run_steps as steps
import cluster_run_watch
import cluster_window
import job_failures
import job_types
import update_settings
import user_notices
from app.db import group_tree, group_usage
from routers import inventory, patches
from routers import jobs as jobs_router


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
        await cr.ensure_schema(self.pool)  # with the automatic runs' part (cluster_run_auto)
        await cluster_run_logs.ensure_schema(self.pool)  # as main.py: else every upkeep logs "relation cluster_run_logs does not exist"
        await cluster_run_watch.ensure_schema(self.pool)
        await user_notices.ensure_schema(self.pool)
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
            plan = cr._json(await conn.fetchval("SELECT plan FROM cluster_runs WHERE id = $1", run_id)) or []
        where = {n["nodeId"]: n["position"] for n in plan}
        out = []
        for r in rows:
            data = cr._json(r["command_data"]) or {}
            node_id = await self.node_of(r["id"])
            out.append({"id": str(r["id"]), "status": r["status"], "type": r["command_type"], "position": where.get(node_id),
                        "node": data.get("node"), "step": data.get("step") or data.get("from") or data.get("clusterRunStep")})
        return out

    async def node_of(self, instance_id) -> str:
        async with self.pool.acquire() as conn:
            return await conn.fetchval("SELECT node_id FROM job_instances WHERE id = $1", instance_id)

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
        answer = await self.stop(run_id, "window ends")
        self.assertEqual((answer["outcome"], answer["state"], answer["alreadyEnded"]), ("stopped", "stopped", False))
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
        answer = await self.stop(run_id, "first")
        self.assertEqual((answer["outcome"], answer["state"], answer["alreadyEnded"]), ("stopping after the current node", "stopping", False))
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
        self.assertEqual(await self.stop(run_id), {"id": str(run_id), "outcome": "not active (finished)", "state": "finished",
                                                   "alreadyEnded": True})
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


def preview(run_id: str, node: str, step: str, decision: str = "would_do", booted: str = "2026-12-01T00:00:00Z",
            restart_pending: bool = True) -> str:
    """The agent's fresh check before a step of a confirmed run (before the drain: the cluster checks too)"""
    steps_ = [{"step": "precheck", "decision": "would_do", "action": "would check the cluster", "checks": []}] if step == "drain" else []
    steps_.append({"step": step, "decision": decision, "action": f"would {step} {node}", "reason": "test", "checks": []})
    body = {"kind": "cluster_run_report", "runId": run_id, "node": node, "readAt": "2026-12-19T09:00:00Z", "readMs": 40,
            "bootedAt": booted, "local": {"hyperV": False, "restartPending": restart_pending, "build": "26100.1000"}, "steps": steps_}
    return "=== CLUSTER ===\n" + json.dumps(body)


def step_result(run_id: str, step: str, result: str = "done") -> str:
    """The agent's result of a step (the drain's: the roles it moved - none here)"""
    body = {"kind": "cluster_step_result", "runId": run_id, "step": step, "result": result, "reason": f"{step}: {result}",
            "manualContinue": [f"# continue {step}"], "manualRollback": [f"# roll back {step}"]}
    if step == "drain":
        body["drained"] = []
    return json.dumps(body)


# the steps a confirmed run of a file server cluster (no S2D) takes per node and what the agent's check says before them
SKIPPED = {"maintenance_on": "skip", "maintenance_off": "skip", "install": "skip"}


class StepRunDb(RunDb):
    """Runs that change (confirmed, automatic): made as start() makes them, driven as their agents answer"""

    def setUp(self):
        self.restart_pending = True  # what the node reports in a check; with an installation to let through: False
        self.skipped = dict(SKIPPED)  # a test with an installation: the check before the install says what it lets through
        # the restart's wait (90 s) over at the next upkeep round
        self.boot_wait = mock.patch.object(steps, "BOOT_WAIT_SECONDS", 0)
        self.boot_wait.start()
        self.addCleanup(self.boot_wait.stop)

    async def confirmed_run(self, nodes: int = 2, window: bool = True, settings: dict = None, mode: str = "confirm",
                            scripts: dict = None):
        """A confirmed (or automatic) run as start() leaves it: running, node 1's first step (its pre script, else the
        drain) begun - its check handed out, or the script shown"""
        cid, plan = await self.cluster(nodes)
        if window:
            for node in plan:
                await self.window(node["nodeId"])
        run_id = uuid.uuid4()
        kept = {**steps.run_settings({}, {}, nodes), **(settings or {})}
        if scripts:
            kept["scripts"] = {k: cluster_run_auto._digest(v) for k, v in scripts.items()}
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("""
                    INSERT INTO cluster_runs (id, cluster_id, cluster_name, mode, state, started_by, plan, settings, position,
                                              current_step, scripts)
                    VALUES ($1, $2, 'CLU', $5, 'running', 'admin', $3::jsonb, $4::jsonb, 1, $6, $7::jsonb)
                """, run_id, cid, json.dumps(plan), json.dumps(kept), mode, steps.node_steps(kept)[0],
                    json.dumps(scripts) if scripts else None)
                await steps.begin(conn, await self.row(run_id, conn))
        return run_id, plan

    async def window(self, node_id: str, open_now: bool = True) -> None:
        """A window open all day every day (one stretch: a node's whole turn fits), or one that is closed now"""
        async with self.pool.acquire() as conn:
            if open_now:
                await conn.execute("""
                    INSERT INTO maintenance_windows (name, start_time, end_time, days_of_week, timezone, target_type, target_id)
                    VALUES ('all day', '00:00', '23:59:59', '{1,2,3,4,5,6,7}', 'UTC', 'node', $1::uuid)
                """, node_id)
            else:
                await conn.execute("DELETE FROM maintenance_windows WHERE target_id = $1::uuid", node_id)

    async def click(self, run_id, step=None, position=None) -> dict:
        run = await self.row(run_id)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                return await steps.confirm(conn, run_id, step or run["current_step"], position or run["position"], "admin", None, None)

    async def kill(self, cluster_id, on: bool = True) -> None:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await cr.set_kill(conn, cluster_id, on, "alarm" if on else None, "admin", None, None)

    async def answer_next(self, run_id, plan, booted: str = None) -> dict:
        """The node answers its one open job as a healthy file server node would; returns the job"""
        job = await self.pending(run_id)
        self.assertEqual(await self.picked_up(job["id"]), "running")
        node = plan[job["position"] - 1]["name"]
        if job["type"] == cr.PRETEND_JOB:
            await self.answer(job["id"], preview(str(run_id), node, job["step"], self.skipped.get(job["step"], "would_do"),
                                                 booted or "2026-12-01T00:00:00Z", self.restart_pending))
        elif job["type"] == steps.SCRIPT_JOB:
            await self.answer(job["id"], "script ok")
        else:
            await self.answer(job["id"], step_result(str(run_id), job["step"]))
        return job

    async def drive(self, run_id, plan, until=None):
        """Every check answered, every step clicked and done, the restart's wait over at once - until the end or until(run)"""
        booted = None
        for _ in range(300):
            run = await self.row(run_id)
            if run["state"] not in cr.ACTIVE_STATES or (until and until(run)):
                return run
            if run["phase"] == "boot_wait":
                booted = "2099-01-01T00:00:00Z"  # booted after the restart
                await cr.upkeep_once(self.pool)
            elif run["state"] == "waiting" and run["phase"] == "confirm":
                await self.click(run_id)
            else:
                job = await self.answer_next(run_id, plan, booted)
                if job["type"] == cr.PRETEND_JOB and job["step"] != "restart":
                    booted = None
        self.fail("the run did not end")

    async def at(self, run_id, plan, phase: str, step: str, position: int = 1, picked: bool = False):
        """Driven to (phase, step) of a node; picked: its job is picked up by the agent"""
        run = await self.drive(run_id, plan, lambda r: (r["phase"], r["current_step"], r["position"]) == (phase, step, position))
        self.assertEqual((run["phase"], run["current_step"], run["position"]), (phase, step, position), dict(run))
        if picked:
            self.assertEqual(await self.picked_up((await self.pending(run_id))["id"]), "running")
        return await self.row(run_id)

    def every_step_once(self, jobs: list) -> None:
        for job_type in (cr.PRETEND_JOB, steps.STEP_JOB):
            seen = [(j["position"], j["step"]) for j in jobs if j["type"] == job_type]
            self.assertEqual(len(seen), len(set(seen)), [j for j in jobs if j["type"] == job_type])




class ConfirmedRunStates(StepRunDb):
    async def test_running_and_waiting_step_by_step_to_the_end_each_step_once(self):
        run_id, plan = await self.confirmed_run(2)
        run = await self.drive(run_id, plan)
        self.assertEqual((run["state"], run["outcome"]), ("finished", "completed"), run["reason"])
        jobs = await self.jobs(run_id)
        self.every_step_once(jobs)
        done = [(j["position"], j["step"]) for j in jobs if j["type"] == steps.STEP_JOB]
        self.assertEqual(done, [(p, s) for p in (1, 2) for s in ("drain", "restart", "resume", "wait_healthy", "update_check",
                                                                  "failback")] + [(2, "rebalance")])
        # every changing step had its check first and its click
        clicks = [k for k in await self.kinds(run_id) if k == ("confirm", "confirmed")]
        self.assertEqual(len(clicks), 9)

    async def test_a_stop_in_each_phase(self):
        """preview, confirm, window and the restart's wait: stopped at once; a changing step that runs: after it, nothing
        after it; a waiting step: the agent's next poll ends it; the install: when it ended"""
        cases = [("preview", "drain", False, "stopped"), ("preview", "drain", True, "stopped"), ("confirm", "drain", False, "stopped"),
                 ("execute", "drain", False, "stopped"), ("execute", "drain", True, "stopping"),
                 ("execute", "wait_healthy", True, "stopping"), ("boot_wait", "maintenance_off", False, "stopped")]
        for phase, step, picked, right_after in cases:
            with self.subTest(phase=phase, step=step, picked=picked):
                run_id, plan = await self.confirmed_run(2)
                await self.at(run_id, plan, phase, step, picked=picked)
                before = len(await self.jobs(run_id))
                await self.stop(run_id, "window ends")
                run = await self.row(run_id)
                self.assertEqual(run["state"], right_after)
                if right_after == "stopping":
                    if step == "wait_healthy":
                        # the stop reaches the waiting step at the agent's next poll: a cluster_cancel job
                        cancel = [j for j in await self.jobs(run_id) if j["type"] == steps.CANCEL_JOB]
                        self.assertEqual(len(cancel), 1, await self.jobs(run_id))
                        job = next(j for j in await self.jobs(run_id) if j["type"] == steps.STEP_JOB and j["status"] == "running")
                        await self.answer(job["id"], step_result(str(run_id), step, "cancelled"), False)
                        # the step answered before the agent fetched the stop: that job is cancelled with the run's end
                        # (found in round 7: it stayed pending and was handed out after the end)
                        self.assertIn(steps.CANCEL_JOB, cr.RUN_JOB_TYPES)
                        self.assertEqual(await self.picked_up(cancel[0]["id"]), "cancelled")
                    else:
                        job = await self.pending(run_id)
                        await self.answer(job["id"], step_result(str(run_id), step))
                    run = await self.row(run_id)
                self.assertEqual((run["state"], run["outcome"]), ("stopped", "stopped"), run["reason"])
                # the reason the user gave stays with the stop (found in round 7: lost when it ended a waiting step)
                self.assertIn("window ends", run["reason"])
                detail = cr._json(run["stop_detail"])
                self.assertEqual((detail["node"], detail["position"]), (plan[0]["name"], 1), detail)
                # nothing handed out after the stop (apart from the stop of a waiting step), no open job left
                after = [j for j in (await self.jobs(run_id))[before:] if j["type"] != steps.CANCEL_JOB]
                self.assertEqual(after, [])
                self.assertEqual([j for j in await self.jobs(run_id) if j["status"] in ("pending", "queued")], [])
                self.every_step_once(await self.jobs(run_id))

    async def test_a_stop_while_paused_for_the_window_and_during_the_install(self):
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "confirm", "drain")
        await self.window(plan[0]["nodeId"], open_now=False)
        with self.assertRaises(cr.Refused):  # a click for a step the run does not wait for
            await self.click(run_id, "install")
        await self.click(run_id)  # the window closed since the check: the drain pauses
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"]), ("waiting", "window"))
        await cr.upkeep_once(self.pool)  # still closed: still paused, nothing handed out
        self.assertEqual(((await self.row(run_id))["phase"], len(await self.jobs(run_id))), ("window", 1))
        # the window opens: the run resumes with a fresh check of the drain - once, however many upkeep rounds - and
        # the drain itself only after a new click
        await self.window(plan[0]["nodeId"])
        await cr.upkeep_once(self.pool)
        await cr.upkeep_once(self.pool)
        jobs = await self.jobs(run_id)
        self.assertEqual([(j["type"], j["step"]) for j in jobs], [(cr.PRETEND_JOB, "drain"), (cr.PRETEND_JOB, "drain")])
        self.assertEqual(((await self.row(run_id))["state"], (await self.row(run_id))["phase"]), ("running", "preview"))
        await self.answer_next(run_id, plan)
        self.assertEqual(((await self.row(run_id))["state"], (await self.row(run_id))["phase"]), ("waiting", "confirm"))
        self.assertEqual([j for j in await self.jobs(run_id) if j["type"] == steps.STEP_JOB], [])
        await self.window(plan[0]["nodeId"], open_now=False)
        await self.click(run_id)  # paused again
        await self.stop(run_id)
        self.assertEqual((await self.row(run_id))["state"], "stopped")
        self.assertEqual([j for j in await self.jobs(run_id) if j["type"] == steps.STEP_JOB], [])

        # the install: the node's waiting installation is let through; the stop waits for its end
        self.skipped.pop("install")
        self.restart_pending = False
        run_id, plan = await self.confirmed_run(2)
        install = await self.install_job(plan[0]["nodeId"])
        await self.at(run_id, plan, "confirm", "install")
        await self.click(run_id)
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"], [str(i) for i in run["install_instances"]]), ("running", "execute", [install]))
        await self.picked_up(install)
        self.assertEqual((await self.stop(run_id))["outcome"], f"stopping after the current step (install of {plan[0]['name']})")
        await cr.upkeep_once(self.pool)  # still installing: still stopping
        self.assertEqual((await self.row(run_id))["state"], "stopping")
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE job_instances SET status = 'success', completed_at = NOW() WHERE id = $1::uuid", install)
            await conn.execute("""INSERT INTO patch_install_outcomes (node_id, instance_id, kb_id, outcome)
                                  VALUES ($1::uuid, $2::uuid, 'KB5050001', 'installed')""", plan[0]["nodeId"], install)
        await cr.upkeep_once(self.pool)
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["outcome"]), ("stopped", "stopped"), run["reason"])
        self.assertNotIn("restart", [j["step"] for j in await self.jobs(run_id)])

    async def test_an_old_note_that_windows_waits_for_a_restart_does_not_stop_the_released_installation(self):
        """The note is from a poll before the release: the server's round before the node's next poll must not judge by it"""
        self.skipped.pop("install")
        self.restart_pending = False
        run_id, plan = await self.confirmed_run(2)
        install = await self.install_job(plan[0]["nodeId"])
        await self.at(run_id, plan, "confirm", "install")
        note = {"wait": "restart_pending", "message": "Windows waits for a restart"}
        async with self.pool.acquire() as conn:
            await cluster_window.mark_waiting(conn, "job_instances", uuid.UUID(install), note, plan[0]["nodeId"])
        await self.click(run_id)
        await cr.upkeep_once(self.pool)
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["current_step"], run["phase"]), ("running", "install", "execute"), run["reason"])
        # a poll after the release says it again: now it counts, the run stops
        async with self.pool.acquire() as conn:
            await cluster_window.mark_waiting(conn, "job_instances", uuid.UUID(install), note, plan[0]["nodeId"])
        await cr.upkeep_once(self.pool)
        run = await self.row(run_id)
        self.assertEqual(run["state"], "failed")
        self.assertIn("Windows waits for a restart", run["reason"])

    async def test_software_is_not_planned_and_waits_until_the_run_ended(self):
        cid, plan = await self.cluster(2)
        async with self.pool.acquire() as conn:
            for command in ("install_package", "update_package", "uninstall_package"):
                job = await conn.fetchval("""INSERT INTO jobs (name, target_type, target_id, command_type, command_data, created_by)
                    VALUES ('7-Zip', 'device', $1::uuid, $2, '{}'::jsonb, 'admin') RETURNING id""", plan[0]["nodeId"], command)
                await conn.execute("INSERT INTO job_instances (job_id, node_id, status, queued_at) VALUES ($1, $2, 'pending', NOW())",
                                   job, plan[0]["nodeId"])
            self.assertEqual(await steps.node_installs(conn, plan[0]["nodeId"]), [])
        update = await self.install_job(plan[0]["nodeId"])
        async with self.pool.acquire() as conn:
            self.assertEqual([str(r["id"]) for r in await steps.node_installs(conn, plan[0]["nodeId"])], [update])

    async def install_job(self, node_id: str) -> str:
        """A Windows update waiting for the node"""
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO node_available_updates (node_id, kb_id, title, category)
                                  VALUES ($1::uuid, 'KB5050001', '2026-12 Cumulative Update (KB5050001)', 'security')""", node_id)
            job_id = await conn.fetchval("""
                INSERT INTO jobs (name, target_type, target_id, command_type, command_data, created_by)
                VALUES ('Install updates', 'device', $1::uuid, 'patch_install', '{"kb_ids": ["KB5050001"]}'::jsonb, 'admin') RETURNING id
            """, node_id)
            return str(await conn.fetchval("""
                INSERT INTO job_instances (job_id, node_id, status, queued_at) VALUES ($1, $2, 'pending', NOW()) RETURNING id
            """, job_id, node_id))

    async def test_no_answer_or_no_click_in_time(self):
        """the check or a step without an answer: failed (the node as it is, the manual commands kept); no click: stopped"""
        for phase, step, picked, outcome in (("preview", "drain", False, "failed"), ("preview", "drain", True, "failed"),
                                             ("confirm", "drain", False, "stopped"), ("execute", "drain", True, "failed"),
                                             ("execute", "wait_healthy", True, "failed")):
            with self.subTest(phase=phase, step=step, picked=picked):
                run_id, plan = await self.confirmed_run(2)
                await self.at(run_id, plan, phase, step, picked=picked)
                await self.expire(run_id)
                await cr.upkeep_once(self.pool)
                run = await self.row(run_id)
                self.assertEqual((run["state"], run["outcome"]), (outcome if outcome == "failed" else "stopped", outcome),
                                 run["reason"])
                self.assertEqual([j for j in await self.jobs(run_id) if j["status"] in ("pending", "queued")], [])
                # an answer that comes now changes nothing
                late = [j for j in await self.jobs(run_id) if j["status"] == "running"]
                for job in late:
                    await self.answer(job["id"], step_result(str(run_id), step))
                self.assertEqual((await self.row(run_id))["state"], run["state"])
                self.every_step_once(await self.jobs(run_id))
        # the install: not ended within its time limit - its pending installation is cancelled, the run fails
        self.skipped.pop("install")
        self.restart_pending = False
        run_id, plan = await self.confirmed_run(2)
        install = await self.install_job(plan[0]["nodeId"])
        await self.at(run_id, plan, "confirm", "install")
        await self.click(run_id)
        await self.expire(run_id)
        await cr.upkeep_once(self.pool)
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["outcome"]), ("failed", "failed"), run["reason"])
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT status FROM job_instances WHERE id = $1::uuid", install), "cancelled")

    async def test_a_result_or_a_click_twice_moves_the_run_once(self):
        run_id, plan = await self.confirmed_run(2)
        # the check before the drain, sent twice
        job = await self.pending(run_id)
        await self.picked_up(job["id"])
        await self.answer(job["id"], preview(str(run_id), plan[0]["name"], "drain"))
        await self.answer(job["id"], preview(str(run_id), plan[0]["name"], "drain"))
        self.assertEqual(((await self.row(run_id))["phase"], len(await self.jobs(run_id))), ("confirm", 1))
        # the click twice, and one for another step or node: refused, audited
        await self.click(run_id)
        for step, position in (("drain", 1), ("restart", 1), ("drain", 2)):
            with self.assertRaises(cr.Refused):
                await self.click(run_id, step, position)
        drain = await self.pending(run_id)
        self.assertEqual((drain["type"], drain["step"]), (steps.STEP_JOB, "drain"))
        # the drain's result twice
        await self.picked_up(drain["id"])
        await self.answer(drain["id"], step_result(str(run_id), "drain"))
        await self.answer(drain["id"], step_result(str(run_id), "drain"))
        jobs = await self.jobs(run_id)
        self.assertEqual([(j["type"], j["step"]) for j in jobs], [(cr.PRETEND_JOB, "drain"), (steps.STEP_JOB, "drain"),
                                                                 (cr.PRETEND_JOB, "maintenance_on")])
        # a result for the run that does not match its step (another run, another step): the run stops, nothing runs twice
        self.every_step_once(jobs)

    async def test_the_servers_crash_while_it_took_a_step_result_up(self):
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "execute", "drain", picked=True)
        job = await self.pending(run_id)
        before = dict(await self.row(run_id))

        class Crash(Exception):
            pass

        with self.assertRaises(Crash):
            async with self.pool.acquire() as conn:
                async with conn.transaction():
                    await cr.on_job_result(conn, job["id"], True, step_result(str(run_id), "drain"), None)
                    raise Crash()
        after = dict(await self.row(run_id))
        self.assertEqual({k: after[k] for k in ("state", "phase", "current_step", "current_instance", "settings")},
                         {k: before[k] for k in ("state", "phase", "current_step", "current_instance", "settings")})
        await self.answer(job["id"], step_result(str(run_id), "drain"))  # the agent's next try
        run = await self.row(run_id)
        self.assertEqual((run["current_step"], run["phase"]), ("maintenance_on", "preview"))
        self.every_step_once(await self.jobs(run_id))

    async def test_the_agent_restarts_during_a_step(self):
        """its result never comes: the run fails when the step's time is up, the node as it is, the commands of its
        last check kept - the step is not handed out again"""
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "execute", "drain", picked=True)
        await self.expire(run_id)
        await cr.upkeep_once(self.pool)
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["outcome"]), ("failed", "failed"))
        detail = cr._json(run["stop_detail"])
        self.assertEqual((detail["node"], detail["step"]), (plan[0]["name"], "drain"))
        self.assertEqual([j["step"] for j in await self.jobs(run_id) if j["type"] == steps.STEP_JOB], ["drain"])

    async def test_the_restart_must_have_happened(self):
        """after the restart's wait the node's check must come from a node that booted after it - else stopped"""
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "boot_wait", "maintenance_off")
        await cr.upkeep_once(self.pool)
        job = await self.pending(run_id)
        self.assertEqual((job["type"], job["step"]), (cr.PRETEND_JOB, "maintenance_off"))
        await self.picked_up(job["id"])
        await self.answer(job["id"], preview(str(run_id), plan[0]["name"], "maintenance_off", "skip", booted="2026-12-01T00:00:00Z"))
        # C9-8: within the restart's time limit an answer from before the restart is "not back yet" - asked again
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"]), ("running", "boot_wait"), (dict(run), await self.kinds(run_id)))
        await self.past_restart_limit(run_id)
        await cr.upkeep_once(self.pool)
        job = await self.pending(run_id)
        await self.picked_up(job["id"])
        await self.answer(job["id"], preview(str(run_id), plan[0]["name"], "maintenance_off", "skip", booted="2026-12-01T00:00:00Z"))
        run = await self.row(run_id)
        self.assertEqual(run["state"], "failed", (dict(run), await self.kinds(run_id)))
        self.assertIn("did not restart", run["reason"])

    async def past_restart_limit(self, run_id) -> None:
        """The restart's time limit is over (set to 0 minutes)"""
        async with self.pool.acquire() as conn:
            await conn.execute("""UPDATE cluster_runs SET settings = jsonb_set(settings, '{timeouts}',
                                  COALESCE(settings->'timeouts', '{}'::jsonb) || '{"restart": 0}'::jsonb) WHERE id = $1""", run_id)

    async def test_a_node_still_going_down_is_asked_again(self):
        """C9-8, lab 2026-12-20: the first check after the restart was answered while Windows still applied the update
        before the restart (its agent still ran): "cluster not readable: Initialization failure", no boot time. The run
        stopped; the node came back a minute later. Within the restart's time limit that is "not back yet": the check
        goes out again, and the node that booted after the restart goes on. After the limit it stops as before."""
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "boot_wait", "maintenance_off")
        going_down = json.dumps({"kind": "cluster_run_report", "runId": str(run_id), "node": plan[0]["name"],
                                 "readAt": "2026-12-20T09:26:13Z", "steps": [],
                                 "error": "the cluster could not be read: cluster state unknown: cluster service enabled, "
                                          "cluster not readable: Initialization failure "})
        for _ in range(2):
            await cr.upkeep_once(self.pool)
            job = await self.pending(run_id)
            self.assertEqual((job["type"], job["step"]), (cr.PRETEND_JOB, "maintenance_off"))
            await self.picked_up(job["id"])
            await self.answer(job["id"], "=== CLUSTER ===\n" + going_down, success=False)
            run = await self.row(run_id)
            self.assertEqual((run["state"], run["phase"]), ("running", "boot_wait"), (dict(run), await self.kinds(run_id)))
        self.assertNotIn(("error", "failed"), await self.kinds(run_id))
        # ... and its jobs are no failed jobs (each restart left a red one)
        async with self.pool.acquire() as conn:
            asked = [tuple(r) for r in await conn.fetch("""
                SELECT ji.status, ji.waiting_reason FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
                 WHERE j.command_data->>'runId' = $1 AND j.command_type = 'cluster_pretend' AND ji.waiting_reason IS NOT NULL""", str(run_id))]
            failed = await conn.fetchval("""
                SELECT COUNT(*) FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
                 WHERE j.command_data->>'runId' = $1 AND ji.status = 'failed'""", str(run_id))
        self.assertEqual((asked, failed), ([("cancelled", "node_restarting")] * 2, 0))
        async with self.pool.acquire() as conn:
            texts = [r["message"] for r in await conn.fetch(
                "SELECT message FROM cluster_run_events WHERE run_id = $1 AND kind = 'boot_wait' ORDER BY at, id", run_id)]
        self.assertEqual(sum("is not back yet after its restart (the cluster could not be read" in t for t in texts), 2, texts)
        # R10-1 (lab 2026-12-21): the checks asked again say the time left in whole minutes ("within 25.876304816666668 min")
        async with self.pool.acquire() as conn:
            outs = [r["message"] for r in await conn.fetch(
                "SELECT message FROM cluster_run_events WHERE run_id = $1 AND kind = 'dispatch' AND step = 'maintenance_off'", run_id)]
        self.assertTrue(outs and all(re.search(r"answer expected within \d+ min$", t) for t in outs), outs)
        # back: booted after the restart - the run goes on to the next node's turn
        run = await self.drive(run_id, plan, lambda r: r["position"] == 2)
        self.assertEqual((run["state"], run["position"]), ("running", 2), (dict(run), await self.kinds(run_id)))
        # the next node: the same answer after the restart's time limit stops the run
        await self.at(run_id, plan, "boot_wait", "maintenance_off", position=2)
        await self.past_restart_limit(run_id)
        await cr.upkeep_once(self.pool)
        job = await self.pending(run_id)
        await self.picked_up(job["id"])
        await self.answer(job["id"], "=== CLUSTER ===\n" + going_down.replace(plan[0]["name"], plan[1]["name"]))
        run = await self.row(run_id)
        self.assertEqual(run["state"], "failed", (dict(run), await self.kinds(run_id)))
        self.assertIn("Initialization failure", run["reason"])

    async def test_a_storage_job_still_working_is_waited_for(self):
        """C9-15, lab 2026-12-20: right after a failback Windows started a pool Optimize; the next node's check after its
        drain found it New and the run stopped (it ended 45 s later). A step whose failed checks the agent marked Wait
        (Windows still works on the storage) waits and is checked again; once the storage is done it goes on. A failed
        check without the mark stops as before, and so does a wait past the healthy wait's limit."""
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "preview", "maintenance_on", picked=True)
        busy = json.loads(preview(str(run_id), plan[0]["name"], "maintenance_on", "would_stop").split("\n", 1)[1])
        busy["steps"][-1]["checks"] = [
            {"id": "after_drain_storage_jobs", "label": "No storage job, or only repairs Suspended", "value": "Lab S2D-Optimize New",
             "expected": "none or Suspended (JobState 5)", "ok": False, "wait": True},
            {"id": "after_drain_pool", "label": "The storage pool", "value": "Lab S2D Warning", "expected": "Healthy or Warning", "ok": True}]
        job = await self.pending(run_id)
        await self.answer(job["id"], "=== CLUSTER ===\n" + json.dumps(busy))
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"], run["current_step"]), ("running", "storage_wait", "maintenance_on"),
                         (dict(run), await self.kinds(run_id)))
        async with self.pool.acquire() as conn:
            text = await conn.fetchval("SELECT message FROM cluster_run_events WHERE run_id = $1 AND kind = 'storage_wait'", run_id)
        self.assertIn("Windows is still working on the storage (No storage job, or only repairs Suspended: Lab S2D-Optimize New)", text)
        # the retry time is over: the check goes out again; storage done - the step goes on
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_runs SET settings = settings || '{\"storageRetryAt\": \"2000-01-01T00:00:00+00:00\"}'::jsonb "
                               "WHERE id = $1", run_id)
        await cr.upkeep_once(self.pool)
        job = await self.pending(run_id)
        self.assertEqual((job["type"], job["step"]), (cr.PRETEND_JOB, "maintenance_on"))
        run = await self.drive(run_id, plan, lambda r: r["current_step"] != "maintenance_on")
        self.assertEqual(run["state"], "running", (dict(run), await self.kinds(run_id)))
        self.assertNotIn(("finish", "failed"), await self.kinds(run_id))
        # without the mark: stop as before
        await self.at(run_id, plan, "preview", "maintenance_on", position=2, picked=True)
        hard = json.loads(json.dumps(busy).replace(plan[0]["name"], plan[1]["name"]))
        hard["steps"][-1]["checks"][0]["wait"] = None
        job = await self.pending(run_id)
        await self.answer(job["id"], "=== CLUSTER ===\n" + json.dumps(hard))
        run = await self.row(run_id)
        self.assertEqual(run["state"], "failed", (dict(run), await self.kinds(run_id)))

    async def test_a_storage_wait_ends_at_the_healthy_waits_limit(self):
        """C9-15: the wait for the storage counts from its first wait of the step; past the healthy wait's limit it stops"""
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "preview", "maintenance_on", picked=True)
        async with self.pool.acquire() as conn:
            await conn.execute("""UPDATE cluster_runs SET settings = jsonb_set(settings, '{timeouts}',
                                  COALESCE(settings->'timeouts', '{}'::jsonb) || '{"wait_healthy": 0}'::jsonb) WHERE id = $1""", run_id)
        busy = json.loads(preview(str(run_id), plan[0]["name"], "maintenance_on", "would_stop").split("\n", 1)[1])
        busy["steps"][-1]["checks"] = [{"id": "after_drain_storage_jobs", "label": "jobs", "value": "Repair Running",
                                        "expected": "none", "ok": False, "wait": True}]
        job = await self.pending(run_id)
        await self.answer(job["id"], "=== CLUSTER ===\n" + json.dumps(busy))
        run = await self.row(run_id)
        self.assertEqual(run["state"], "failed", (dict(run), await self.kinds(run_id)))

    async def test_the_health_service_on_its_way_online_is_waited_for_then_stops_at_the_limit(self):
        """Q3 (round 10): the SDDC Group Pending or its Health resource Online pending (it moves with the drain) - the agent
        marks the check Wait (ClusterStepRules.HealthServicePendingOnly), the server waits and asks again like C9-15's
        storage wait; still not Online at the healthy wait's limit: the run stops with the check's value as reason"""
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "preview", "drain", picked=True)
        pending = json.loads(preview(str(run_id), plan[0]["name"], "drain", "would_stop").split("\n", 1)[1])
        pending["steps"][-1]["checks"] = [
            {"id": "health_service", "label": "The S2D Health Service is Online", "value": "SDDC Group Pending; Health Online pending",
             "expected": "Online", "ok": False, "wait": True}]
        pending["steps"][-1]["reason"] = "The S2D Health Service is Online: SDDC Group Pending; Health Online pending"
        job = await self.pending(run_id)
        await self.answer(job["id"], "=== CLUSTER ===\n" + json.dumps(pending))
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"], run["current_step"]), ("running", "storage_wait", "drain"),
                         (dict(run), await self.kinds(run_id)))
        async with self.pool.acquire() as conn:
            text = await conn.fetchval("SELECT message FROM cluster_run_events WHERE run_id = $1 AND kind = 'storage_wait'", run_id)
        self.assertIn("The S2D Health Service is Online: SDDC Group Pending; Health Online pending", text)
        # asked again; the limit is now over (its first wait counted): the same answer stops, the reason the check's value
        async with self.pool.acquire() as conn:
            await conn.execute("""UPDATE cluster_runs SET settings = jsonb_set(settings || '{"storageRetryAt": "2000-01-01T00:00:00+00:00"}'::jsonb,
                                  '{timeouts}', COALESCE(settings->'timeouts', '{}'::jsonb) || '{"wait_healthy": 0}'::jsonb) WHERE id = $1""", run_id)
        await cr.upkeep_once(self.pool)
        job = await self.pending(run_id)
        self.assertEqual((job["type"], job["step"]), (cr.PRETEND_JOB, "drain"))
        await self.picked_up(job["id"])
        await self.answer(job["id"], "=== CLUSTER ===\n" + json.dumps(pending))
        run = await self.row(run_id)
        self.assertEqual(run["state"], "failed", (dict(run), await self.kinds(run_id)))
        self.assertIn("Online pending", run["reason"] or "")

    async def test_a_blocking_health_fault_is_not_waited_for(self):
        """Q1 (round 10): an Error/Critical Health Service fault (check health_faults, never marked Wait) stops the step
        at once - no storage wait"""
        run_id, plan = await self.confirmed_run(2)
        await self.at(run_id, plan, "preview", "drain", picked=True)
        fault = json.loads(preview(str(run_id), plan[0]["name"], "drain", "would_stop").split("\n", 1)[1])
        fault["steps"][-1]["checks"] = [
            {"id": "health_faults", "label": "No Health Service fault of severity Error/Critical on the cluster's storage",
             "value": "Critical / Error: Microsoft.Health.FaultType.PhysicalDisk.FailedMedia (Disk 1003)",
             "expected": "none blocking (Warning and below shown only)", "ok": False}]
        fault["steps"][-1]["reason"] = "Health Service fault: Critical / Error: Microsoft.Health.FaultType.PhysicalDisk.FailedMedia (Disk 1003)"
        job = await self.pending(run_id)
        await self.answer(job["id"], "=== CLUSTER ===\n" + json.dumps(fault))
        run = await self.row(run_id)
        self.assertEqual(run["state"], "failed", (dict(run), await self.kinds(run_id)))
        self.assertIn("FailedMedia", run["reason"] or "")
        self.assertNotIn(("storage_wait", "waiting"), await self.kinds(run_id))

    async def test_the_restart_check_does_not_depend_on_the_servers_clock(self):
        """Found in round 7: the time of the restart came from the server's clock, the reports' times from the
        database's - a server clock 10 minutes ahead made the first check after the restart look older than the restart,
        and a node that did not restart went on. The restart's time is the database's now."""
        ahead = datetime.now(timezone.utc) + timedelta(minutes=10)

        class Ahead(datetime):
            @classmethod
            def now(cls, tz=None):
                return ahead if tz is not None else ahead.replace(tzinfo=None)

        run_id, plan = await self.confirmed_run(2)
        with mock.patch.object(steps, "datetime", Ahead):
            await self.at(run_id, plan, "boot_wait", "maintenance_off")
        await cr.upkeep_once(self.pool)
        job = await self.pending(run_id)
        await self.picked_up(job["id"])
        # booted a minute before the restart: it did not restart
        booted = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        await self.answer(job["id"], preview(str(run_id), plan[0]["name"], "maintenance_off", "skip", booted=booted))
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"]), ("running", "boot_wait"), (run["reason"], await self.kinds(run_id)))
        await self.past_restart_limit(run_id)
        await cr.upkeep_once(self.pool)
        job = await self.pending(run_id)
        await self.picked_up(job["id"])
        await self.answer(job["id"], preview(str(run_id), plan[0]["name"], "maintenance_off", "skip", booted=booted))
        run = await self.row(run_id)
        self.assertEqual(run["state"], "failed", (run["reason"], await self.kinds(run_id)))
        self.assertIn("did not restart", run["reason"])

    async def test_the_server_away_moves_the_deadline_and_fails_nothing(self):
        run_id, _ = await self.pretend_run(2)
        before = (await self.row(run_id))["step_deadline"]
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO system_settings (key, value) VALUES ($1, to_char((NOW() - interval '10 minutes') AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS') || '+00:00')
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
            """, cr.HEARTBEAT_KEY)
        await cr.upkeep_once(self.pool)
        run = await self.row(run_id)
        self.assertEqual(run["state"], "running")
        self.assertGreaterEqual((run["step_deadline"] - before).total_seconds(), 590)
        self.assertIn(("outage", "deadline_moved"), await self.kinds(run_id))


SCRIPTS = {"pre": "Write-Output 'pre'", "post": "Write-Output 'post'"}


class AutomaticRunStates(StepRunDb):
    """An automatic run: the same states without a click (wait_click goes on at once), the cluster's pre and post
    scripts as steps, and a stopped or failed automatic run switches the cluster's automatic runs off"""

    async def auto_on(self, cluster_id) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO cluster_run_settings (cluster_id, auto_enabled, auto_by, auto_at) VALUES ($1, true, 'admin', NOW())
                ON CONFLICT (cluster_id) DO UPDATE SET auto_enabled = true
            """, cluster_id)

    async def auto_state(self, cluster_id) -> dict:
        async with self.pool.acquire() as conn:
            return (await cluster_run_auto.cluster_state(conn, cluster_id))["auto"]

    async def test_running_without_a_click_each_step_and_script_once(self):
        run_id, plan = await self.confirmed_run(2, mode="auto", scripts=SCRIPTS)
        run = await self.drive(run_id, plan)
        self.assertEqual((run["state"], run["outcome"]), ("finished", "completed"), run["reason"])
        jobs = await self.jobs(run_id)
        self.every_step_once(jobs)
        scripts = [(j["position"], j["step"]) for j in jobs if j["type"] == steps.SCRIPT_JOB]
        self.assertEqual(scripts, [(1, "pre_script"), (1, "post_script"), (2, "pre_script"), (2, "post_script")])
        self.assertEqual(len(scripts), len(set(scripts)))
        # never waiting for a click
        self.assertNotIn("waiting", [k for k, _ in await self.kinds(run_id)])
        self.assertNotIn("confirm", [k for k, _ in await self.kinds(run_id)])

    async def test_a_confirmed_run_shows_the_script_and_waits_for_its_click(self):
        run_id, plan = await self.confirmed_run(2, scripts=SCRIPTS)
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"], run["current_step"]), ("waiting", "confirm", "pre_script"))
        self.assertEqual(await self.jobs(run_id), [])  # nothing handed out before the click
        await self.click(run_id)
        with self.assertRaises(cr.Refused):
            await self.click(run_id, "pre_script", 1)  # a second click
        self.assertEqual([(j["type"], j["step"]) for j in await self.jobs(run_id)], [(steps.SCRIPT_JOB, "pre_script")])

    async def test_a_stop_and_no_answer_during_a_script(self):
        for picked, ending in ((False, "stop"), (True, "stop"), (True, "deadline")):
            with self.subTest(picked=picked, ending=ending):
                run_id, plan = await self.confirmed_run(2, mode="auto", scripts=SCRIPTS)
                run = await self.row(run_id)
                await self.auto_on(run["cluster_id"])
                job = await self.pending(run_id)
                self.assertEqual((job["type"], job["step"]), (steps.SCRIPT_JOB, "pre_script"))
                if picked:
                    await self.picked_up(job["id"])
                if ending == "stop":
                    await self.stop(run_id, "window ends")
                    if picked:  # the script runs: it ends first
                        self.assertEqual((await self.row(run_id))["state"], "stopping")
                        await self.answer(job["id"], "script ok")
                else:
                    await self.expire(run_id)
                    await cr.upkeep_once(self.pool)
                run = await self.row(run_id)
                self.assertEqual(run["state"], "stopped" if ending == "stop" else "failed", run["reason"])
                self.assertEqual([j for j in await self.jobs(run_id) if j["status"] in ("pending", "queued")], [])
                self.assertEqual([j["type"] for j in await self.jobs(run_id)], [steps.SCRIPT_JOB])
                # a stopped or failed automatic run switches the cluster's automatic runs off
                auto = await self.auto_state(run["cluster_id"])
                self.assertEqual((auto["on"], str(run_id) in (auto["offReason"] or "")), (False, True), auto)

    async def test_a_failed_pre_script_stops_before_anything_changes(self):
        run_id, plan = await self.confirmed_run(2, mode="auto", scripts=SCRIPTS)
        job = await self.pending(run_id)
        await self.picked_up(job["id"])
        await self.answer(job["id"], "not ready", success=False)
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["outcome"]), ("failed", "failed"))
        self.assertEqual([j["type"] for j in await self.jobs(run_id)], [steps.SCRIPT_JOB])

    async def test_the_run_end_cancels_its_script_job_not_picked_up(self):
        """found in round 7 (B: the stop's cluster_cancel): nothing of the run is handed out after its end - its script
        job too"""
        run_id, plan = await self.confirmed_run(2, mode="auto", scripts=SCRIPTS)
        job = await self.pending(run_id)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await cr.finish(conn, await self.row(run_id, conn), "failed", "failed", "test end")
        self.assertEqual(await self.picked_up(job["id"]), "cancelled")


if __name__ == "__main__":
    unittest.main()


class InstallLock(RunDb):
    """C8-12: a run's start and the install gate take the same lock (octofleet-cluster-install:<cluster>) - proven with
    two connections that no install is handed out between a start's checks and its run, either way round"""

    async def members(self, plan, name):
        import cluster_guard
        async with self.pool.acquire() as conn:
            await conn.execute(cluster_guard.SCHEMA_COLUMN)
            for node in plan:
                await conn.execute("INSERT INTO system_current (node_id, cluster) VALUES ($1::uuid, $2::jsonb) "
                                   "ON CONFLICT (node_id) DO UPDATE SET cluster = EXCLUDED.cluster", node["nodeId"],
                                   json.dumps({"member": True, "state": "member", "name": name}))

    def plan_of(self, cid, plan, name):
        async def preview(conn, cluster_id, mode, accept=None, when="window", staged=False):
            return {"cluster": name, "refusals": [], "order": [dict(n) for n in plan], "settings": {}, "accept": {},
                    "related": [], "hyperVState": None, "inventoryAt": None, "capacity": None, "driverOks": []}
        return preview

    async def test_a_start_holds_the_gate_until_its_run_is_in(self):
        cid, plan = await self.cluster(2)
        name = f"CLU-{cid.hex[:6]}"
        await self.members(plan, name)
        cluster = {"member": True, "state": "member", "name": name}
        gate_seen = asyncio.Event()
        release = asyncio.Event()
        real_preview = self.plan_of(cid, plan, name)

        async def held_preview(conn, cluster_id, mode, accept=None, when="window", staged=False):
            gate_seen.set()
            await release.wait()   # the start holds the lock here, between its checks and its insert
            return await real_preview(conn, cluster_id, mode, accept, when)

        async with self.pool.acquire() as a, self.pool.acquire() as b:
            with mock.patch.object(cr, "preview", held_preview):
                async def start():
                    async with a.transaction():
                        return await cr.start(a, cid, "pretend", "admin", None, None)
                starting = asyncio.create_task(start())
                await asyncio.wait_for(gate_seen.wait(), 10)

                async def poll():
                    async with b.transaction():
                        return await cluster_window.gate(b, plan[1]["nodeId"], cluster, forced=True)
                polling = asyncio.create_task(poll())
                await asyncio.sleep(1.0)
                self.assertFalse(polling.done(), "the gate waits for the start's lock")
                release.set()
                run = await asyncio.wait_for(starting, 20)
                detail = await asyncio.wait_for(polling, 20)
        # the gate read after the run was in: held by it - no install between the start's checks and its run
        self.assertEqual((detail["wait"], detail["run_id"]), (cluster_window.CLUSTER_RUN, run["id"]))

    async def test_a_start_waits_for_an_install_handed_out_and_refuses(self):
        cid, plan = await self.cluster(2)
        name = f"CLU-{cid.hex[:6]}"
        await self.members(plan, name)
        cluster = {"member": True, "state": "member", "name": name}
        job = await self.install_job(plan[1]["nodeId"])
        async with self.pool.acquire() as conn:   # opted out: only then an update goes outside a run
            await cr.set_runs_only(conn, cid, False, "test", "admin", None, None)
        async with self.pool.acquire() as a, self.pool.acquire() as b:
            with mock.patch.object(cr, "preview", self.plan_of(cid, plan, name)):
                tr = b.transaction()
                await tr.start()
                # the poll: the gate lets the (forced) install go and it is marked handed out in the same transaction
                self.assertIsNone(await cluster_window.gate(b, plan[1]["nodeId"], cluster, forced=True))
                await b.execute("UPDATE job_instances SET status = 'queued', started_at = NOW() WHERE id = $1::uuid", job)

                async def start():
                    async with a.transaction():
                        return await cr.start(a, cid, "confirm", "admin", None, None)
                starting = asyncio.create_task(start())
                await asyncio.sleep(1.0)
                self.assertFalse(starting.done(), "the start waits for the poll's lock")
                await tr.commit()
                with self.assertRaises(cr.Refused) as refused:
                    await asyncio.wait_for(starting, 20)
        self.assertEqual(refused.exception.refusals[0]["code"], "install_running")
        self.assertEqual(refused.exception.refusals[0]["node"], plan[1]["name"])
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM cluster_runs WHERE cluster_id = $1", cid), 0)

    async def install_job(self, node_id: str) -> str:
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO node_available_updates (node_id, kb_id, title, category)
                                  VALUES ($1::uuid, 'KB5050001', '2026-12 Cumulative Update (KB5050001)', 'security')""", node_id)
            job_id = await conn.fetchval("""
                INSERT INTO jobs (name, target_type, target_id, command_type, command_data, created_by)
                VALUES ('Install updates', 'device', $1::uuid, 'patch_install', '{"kb_ids": ["KB5050001"]}'::jsonb, 'admin') RETURNING id
            """, node_id)
            return str(await conn.fetchval("""
                INSERT INTO job_instances (job_id, node_id, status, queued_at) VALUES ($1, $2, 'pending', NOW()) RETURNING id
            """, job_id, node_id))


class StagedInstallChecks(StepRunDb):
    """R10-2 (lab 2026-12-21): a staged install waited for its click with no check at all ("no check on the node before")
    and without the run's current node - the start's staged guards are read again before the click and after it"""

    async def staged_run(self, nodes: int = 2):
        cid, plan = await self.cluster(nodes)
        async with self.pool.acquire() as conn:
            for node in plan:
                await self.window(node["nodeId"])
            # Windows Update never installs by itself on any node or restarts (AUOptions 7)
            await conn.execute("""UPDATE failover_cluster_nodes SET local = local ||
                                   '{"autoInstall": false, "autoUpdate": "AUOptions 7: notify", "pendingRollups": []}'::jsonb
                                   WHERE cluster_id = $1""", cid)
        run_id = uuid.uuid4()
        kept = steps.run_settings({"staged": True}, {}, nodes)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("""
                    INSERT INTO cluster_runs (id, cluster_id, cluster_name, mode, state, started_by, plan, settings, position,
                                              current_step)
                    VALUES ($1, $2, 'CLU', 'confirm', 'running', 'admin', $3::jsonb, $4::jsonb, 1, 'stage_install')
                """, run_id, cid, json.dumps(plan), json.dumps(kept))
                await steps.begin(conn, await self.row(run_id, conn))
        return run_id, plan, cid

    async def waiting_step(self, run_id) -> dict:
        async with self.pool.acquire() as conn:
            detail = await conn.fetchval("""SELECT detail FROM cluster_run_events WHERE run_id = $1 AND kind = 'waiting'
                                             ORDER BY at DESC, id DESC LIMIT 1""", run_id)
        return (cr._json(detail) or {}).get("step") or {}

    async def auto_install(self, cid, node: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("""UPDATE failover_cluster_nodes m SET local = m.local || '{"autoInstall": true, "autoUpdate": "AUOptions 4"}'::jsonb
                                    FROM nodes n WHERE n.id = m.node_id AND m.cluster_id = $1 AND n.hostname = $2""", cid, node)

    async def test_the_staged_install_waits_with_its_checks_and_its_node(self):
        run_id, plan, _ = await self.staged_run(2)
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"], run["current_step"]), ("waiting", "confirm", "stage_install"), dict(run))
        self.assertEqual(str(run["current_node_id"]), plan[0]["nodeId"])
        step = await self.waiting_step(run_id)
        self.assertEqual([(c["id"], c["ok"]) for c in step["checks"]], [("staged_policy", True), ("staged_updates", True)], step)
        self.assertIn("checked again right before", step["reason"])
        self.assertNotIn("no check", json.dumps(step))
        # node 2's turn: the current node follows (it named node 1 while node 2 waited - lab 2026-12-21)
        run = await self.drive(run_id, plan, lambda r: (r["current_step"], r["position"], r["phase"]) == ("stage_install", 2, "confirm"))
        self.assertEqual(str(run["current_node_id"]), plan[1]["nodeId"])

    async def test_a_node_that_may_install_by_itself_stops_the_run_before_the_wait(self):
        run_id, plan, cid = await self.staged_run(2)
        await self.drive(run_id, plan, lambda r: (r["current_step"], r["position"]) == ("stage_health", 1))
        await self.auto_install(cid, plan[1]["name"])  # changed while node 1 installed
        run = await self.drive(run_id, plan)
        self.assertEqual(run["state"], "failed", dict(run))
        self.assertIn("Windows Update installs by itself", run["reason"])
        self.assertIn(plan[1]["name"], run["reason"])
        self.assertEqual(run["position"], 2)

    async def test_a_policy_changed_while_waiting_for_the_click_lets_nothing_through(self):
        run_id, plan, cid = await self.staged_run(2)
        await self.auto_install(cid, plan[0]["name"])  # after the wait began, before the click
        await self.click(run_id)
        run = await self.row(run_id)
        self.assertEqual(run["state"], "failed", dict(run))
        self.assertIn("not safe any more", run["reason"])
        self.assertIsNone(run["install_instances"])
        self.assertNotIn(("install", "released"), await self.kinds(run_id))


class RunsOnlyDefaults(RunDb):
    """C8-11 on a real database: Windows updates only through cluster runs is every cluster's default; an admin
    can opt out, audited"""

    async def test_the_default_the_opt_out_and_back(self):
        cid, _ = await self.cluster(2)   # no S2D
        async with self.pool.acquire() as conn:
            state = await cr.runs_only_state(conn, cid)
            self.assertEqual((state["on"], state["set"]), (True, None))
            off = await cr.set_runs_only(conn, cid, False, "night window", "admin", None, None)
            self.assertEqual((off["on"], off["set"], off["reason"]), (False, False, "night window"))
            audit = await conn.fetchrow("SELECT action, details FROM audit_log WHERE resource_id = $1 ORDER BY id DESC LIMIT 1", str(cid))
            details = json.loads(audit["details"]) if isinstance(audit["details"], str) else audit["details"]
            self.assertEqual((audit["action"], details["before"], details["after"]),
                             ("cluster_run.runs_only", True, False))
            back = await cr.set_runs_only(conn, cid, None, None, "admin", None, None)
            self.assertEqual((back["on"], back["set"]), (True, None))
