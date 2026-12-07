"""Job runs no agent finishes (job_upkeep): queued ones back to pending, running ones failed after their deadline."""

import asyncio
import inspect
import json
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock

import asyncpg

import job_failures
import job_results
import job_upkeep
from routers.jobs import late_result_note


class Wiring(unittest.TestCase):
    def test_lifespan_starts_and_stops_the_upkeep(self):
        import main
        start, stop = inspect.getsource(main.lifespan).split("yield", 1)
        self.assertIn("job_upkeep.upkeep_loop(db_pool)", start)
        self.assertIn("job_upkeep_task.cancel()", stop)

    def test_the_agent_poll_does_not_update_other_nodes_instances(self):
        """The poll used to run one UPDATE over every node's queued instances on each request."""
        import main
        src = inspect.getsource(main.get_pending_jobs)
        self.assertNotIn("SET status = 'pending'", src)
        self.assertNotIn("ji.status = 'queued'", src)

    def test_late_result_note(self):
        self.assertIn("cancelled", late_result_note("cancelled", None))
        self.assertIn("timeout", late_result_note("failed", job_upkeep.TIMED_OUT_MESSAGE))
        self.assertIsNone(late_result_note("failed", "exit code 1"))
        self.assertIsNone(late_result_note("running", None))
        self.assertIsNone(late_result_note("queued", None))


class Loop(unittest.IsolatedAsyncioTestCase):
    async def test_an_error_is_logged_and_the_loop_goes_on_cancel_ends_it(self):
        calls = []

        async def once(pool):
            calls.append(pool)
            if len(calls) == 1:
                raise RuntimeError("database gone")
            raise asyncio.CancelledError

        with mock.patch.object(job_upkeep, "upkeep_once", once), \
                mock.patch.object(job_upkeep.asyncio, "sleep", mock.AsyncMock()), \
                self.assertLogs("job_upkeep", "ERROR") as logs:
            with self.assertRaises(asyncio.CancelledError):
                await job_upkeep.upkeep_loop("pool")
        self.assertEqual(len(calls), 2)
        self.assertIn("Job upkeep failed", logs.output[0])


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class Upkeep(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "jobupkeep_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name,
                                              min_size=1, max_size=2)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
            self.node = await conn.fetchval(
                "INSERT INTO nodes (node_id, hostname) VALUES ('upkeep-a', 'app-server-01') RETURNING id")
        await job_failures.ensure_schema(self.pool)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def instance(self, status: str, seconds_ago: float, timeout=300, command_type="run",
                       command_data=None) -> uuid.UUID:
        """An instance whose state (and start, for running) is seconds_ago old."""
        async with self.pool.acquire() as conn:
            job = await conn.fetchval("""INSERT INTO jobs (name, target_type, command_type, command_data, timeout_seconds)
                                         VALUES ('upkeep test', 'device', $1, $2::jsonb, $3) RETURNING id""",
                                      command_type, json.dumps(command_data or {}), timeout)
            return await conn.fetchval("""
                INSERT INTO job_instances (job_id, node_id, status, queued_at, updated_at, started_at)
                VALUES ($1, $2, $3, NOW() - make_interval(secs => $4), NOW() - make_interval(secs => $4),
                        CASE WHEN $3 = 'running' THEN NOW() - make_interval(secs => $4) END)
                RETURNING id""", job, str(self.node), status, seconds_ago)

    async def state(self, instance):
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT status, error_message, completed_at FROM job_instances WHERE id = $1",
                                      instance)
            logs = await conn.fetch("SELECT level, message FROM job_logs WHERE instance_id = $1", instance)
        return row["status"], row["error_message"], row["completed_at"], [(r["level"], r["message"]) for r in logs]

    async def test_queued_past_the_job_timeout_goes_back_to_pending(self):
        old = await self.instance("queued", 400, timeout=300)
        fresh = await self.instance("queued", 200, timeout=300)
        default = await self.instance("queued", 400, timeout=None)  # NULL: the agents' 300 s
        self.assertEqual(await job_upkeep.upkeep_once(self.pool, margin_seconds=600), (2, 0))
        self.assertEqual((await self.state(old))[0], "pending")
        self.assertEqual((await self.state(fresh))[0], "queued")
        self.assertEqual((await self.state(default))[0], "pending")

    async def test_running_past_its_deadline_fails_with_a_note_inside_it_is_untouched(self):
        # run job, 300 s: the agent allows 300 + 2 x 75 (pre/post script) = 450 s; margin 60 -> 510 s
        lost = await self.instance("running", 520)
        working = await self.instance("running", 500)
        self.assertEqual(await job_upkeep.upkeep_once(self.pool, margin_seconds=60), (0, 1))
        status, error, completed, logs = await self.state(lost)
        self.assertEqual(status, "failed")
        self.assertEqual(error, job_upkeep.TIMED_OUT_MESSAGE)
        self.assertIsNotNone(completed)
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0][0], "error")
        self.assertIn("510 s after the start", logs[0][1])
        self.assertEqual((await self.state(working))[:3], ("running", None, None))
        # a second round changes nothing
        self.assertEqual(await job_upkeep.upkeep_once(self.pool, margin_seconds=60), (0, 0))

    async def test_timeout_null_counts_as_300_seconds(self):
        lost = await self.instance("running", 520, timeout=None)
        working = await self.instance("running", 500, timeout=None)
        await job_upkeep.upkeep_once(self.pool, margin_seconds=60)
        self.assertEqual((await self.state(lost))[0], "failed")
        self.assertEqual((await self.state(working))[0], "running")

    async def test_the_command_timeout_counts_when_larger_non_numeric_values_are_ignored(self):
        # Linux run jobs use command_data.timeout: 3600 s -> deadline 5400 + 60
        long = await self.instance("running", 3000, timeout=300, command_data={"command": "x", "timeout": 3600})
        as_text = await self.instance("running", 3000, timeout=300, command_data={"timeout": "3600"})
        bad = [await self.instance("running", 520, timeout=300, command_data={"timeout": value})
               for value in ("abc", "1e9", "-5", "", {"nested": 1}, [1], None, True, "99999999999999999999")]
        self.assertEqual(await job_upkeep.upkeep_once(self.pool, margin_seconds=60), (0, len(bad)))
        self.assertEqual((await self.state(long))[0], "running")
        self.assertEqual((await self.state(as_text))[0], "running")
        for instance in bad:
            self.assertEqual((await self.state(instance))[0], "failed")

    async def test_a_command_data_that_is_not_an_object_is_ignored(self):
        async with self.pool.acquire() as conn:
            job = await conn.fetchval("""INSERT INTO jobs (name, target_type, command_type, command_data, timeout_seconds)
                                         VALUES ('x', 'device', 'run', '"a string"'::jsonb, 300) RETURNING id""")
            lost = await conn.fetchval("""INSERT INTO job_instances (job_id, node_id, status, updated_at, started_at)
                                          VALUES ($1, $2, 'running', NOW() - interval '1 hour', NOW() - interval '1 hour')
                                          RETURNING id""", job, str(self.node))
        self.assertEqual(await job_upkeep.upkeep_once(self.pool, margin_seconds=60), (0, 1))
        self.assertEqual((await self.state(lost))[0], "failed")

    async def test_patch_jobs_get_at_least_an_hour(self):
        # the agents' own limits: Windows installs 30 min, Linux installs 60 min, scans up to 20 min + upload
        install = await self.instance("running", 3000, timeout=300, command_type="patch_install")
        scan = await self.instance("running", 3000, timeout=300, command_type="patch_scan")
        lost = await self.instance("running", 3700, timeout=300, command_type="patch_install")
        self.assertEqual(await job_upkeep.upkeep_once(self.pool, margin_seconds=60), (0, 1))
        self.assertEqual((await self.state(install))[0], "running")
        self.assertEqual((await self.state(scan))[0], "running")
        self.assertEqual((await self.state(lost))[0], "failed")

    async def test_service_reconcile_gets_the_timeout_per_package_twice(self):
        # Windows: choco, then winget, each up to the timeout, per package: 3 packages -> 300 * 7
        data = {"packages": {"windows": ["a", "b", "c"], "linux": ["a"]}}
        working = await self.instance("running", 2000, timeout=300, command_type="service_reconcile",
                                      command_data=data)
        lost = await self.instance("running", 2200, timeout=300, command_type="service_reconcile",
                                   command_data=data)
        self.assertEqual(await job_upkeep.upkeep_once(self.pool, margin_seconds=60), (0, 1))
        self.assertEqual((await self.state(working))[0], "running")
        self.assertEqual((await self.state(lost))[0], "failed")

    async def test_service_reconcile_counts_the_packages_of_the_servers_jobs(self):
        """routers/services_mgmt.py puts them in serviceDefinition.requiredPackages; only packages was counted, so
        a reconcile with 3 packages got 300 s instead of 300 * 7 before it was failed."""
        data = {"type": "service_reconcile", "role": "primary", "assignmentId": "a-1",
                "serviceDefinition": {"serviceName": "web", "requiredPackages": ["nginx", "certbot", "logrotate"]}}
        working = await self.instance("running", 2000, timeout=300, command_type="service_reconcile",
                                      command_data=data)
        lost = await self.instance("running", 2200, timeout=300, command_type="service_reconcile",
                                   command_data=data)
        split = {"serviceDefinition": {"requiredPackages": {"windows": ["a", "b", "c"], "linux": []}}}
        working_split = await self.instance("running", 2000, timeout=300, command_type="service_reconcile",
                                            command_data=split)
        odd = {"serviceDefinition": {"requiredPackages": "nginx"}}  # not a list: counts 0, no SQL error
        lost_odd = await self.instance("running", 400, timeout=300, command_type="service_reconcile",
                                       command_data=odd)
        self.assertEqual(await job_upkeep.upkeep_once(self.pool, margin_seconds=60), (0, 2))
        self.assertEqual((await self.state(working))[0], "running")
        self.assertEqual((await self.state(working_split))[0], "running")
        self.assertEqual((await self.state(lost))[0], "failed")
        self.assertEqual((await self.state(lost_odd))[0], "failed")

    async def test_finished_and_cancelled_instances_are_not_touched(self):
        rows = [await self.instance(s, 100000) for s in ("success", "failed", "cancelled", "pending")]
        self.assertEqual(await job_upkeep.upkeep_once(self.pool, margin_seconds=0), (0, 0))
        for instance, status in zip(rows, ("success", "failed", "cancelled", "pending")):
            self.assertEqual((await self.state(instance))[:2], (status, None))

    async def test_batches_bounded_per_statement_and_per_round(self):
        for _ in range(5):
            await self.instance("running", 100000)
            await self.instance("queued", 100000)
        self.assertEqual(await job_upkeep.upkeep_once(self.pool, batch=2, margin_seconds=60, max_batches=1), (2, 2))
        self.assertEqual(await job_upkeep.upkeep_once(self.pool, batch=2, margin_seconds=60), (3, 3))

    async def test_rows_another_worker_holds_are_skipped(self):
        held = await self.instance("running", 100000)
        free = await self.instance("running", 100000)
        async with self.pool.acquire() as other:
            async with other.transaction():
                await other.execute("SELECT 1 FROM job_instances WHERE id = $1 FOR UPDATE", held)
                self.assertEqual(await asyncio.wait_for(
                    job_upkeep.upkeep_once(self.pool, margin_seconds=60), 10), (0, 1))
        self.assertEqual((await self.state(held))[0], "running")
        self.assertEqual((await self.state(free))[0], "failed")

    async def deployment(self, *nodes) -> uuid.UUID:
        """An in-progress patch deployment with one pending result per node."""
        async with self.pool.acquire() as conn:
            deployment = await conn.fetchval(
                "INSERT INTO patch_deployments (name, status) VALUES ('upkeep test', 'in_progress') RETURNING id")
            for node in nodes:
                await conn.execute("INSERT INTO patch_deployment_results (deployment_id, node_id) VALUES ($1, $2)",
                                   deployment, node)
        return deployment

    async def deployment_state(self, deployment):
        async with self.pool.acquire() as conn:
            status = await conn.fetchval("SELECT status FROM patch_deployments WHERE id = $1", deployment)
            results = await conn.fetch("SELECT node_id, status, error_message FROM patch_deployment_results "
                                       "WHERE deployment_id = $1", deployment)
        return status, {r["node_id"]: (r["status"], r["error_message"]) for r in results}

    async def test_a_timed_out_patch_install_fails_its_deployment_results(self):
        """Before, the deployment result stayed pending for good and the deployment never completed."""
        async with self.pool.acquire() as conn:
            other = await conn.fetchval(
                "INSERT INTO nodes (node_id, hostname) VALUES ('upkeep-b', 'app-server-02') RETURNING id")
        alone = await self.deployment(self.node)
        shared = await self.deployment(self.node, other)
        for deployment in (alone, shared):
            await self.instance("running", 4000, command_type="patch_install",
                                command_data={"deployment_id": str(deployment), "patches": []})
        # a run job naming a deployment is not a patch installation: its deployment is untouched
        untouched = await self.deployment(self.node)
        await self.instance("running", 4000, command_data={"deployment_id": str(untouched)})

        self.assertEqual(await job_upkeep.upkeep_once(self.pool, margin_seconds=60), (0, 3))
        timed_out = ("failed", job_upkeep.TIMED_OUT_MESSAGE)
        self.assertEqual(await self.deployment_state(alone), ("completed", {self.node: timed_out}))
        self.assertEqual(await self.deployment_state(shared),
                         ("in_progress", {self.node: timed_out, other: ("pending", None)}))
        self.assertEqual(await self.deployment_state(untouched), ("in_progress", {self.node: ("pending", None)}))


    async def test_a_cancelled_patch_install_excludes_its_deployment_results(self):
        """What DELETE /jobs/{id} does for the runs it cancels (one call for all of them)."""
        deployment = await self.deployment(self.node)
        run = await self.instance("pending", 10, command_type="patch_install",
                                  command_data={"deployment_id": str(deployment), "patches": []})
        async with self.pool.acquire() as conn:
            self.assertEqual(await job_results.close_deployment_results(conn, [run], "excluded", "Job cancelled"), 1)
            self.assertEqual(await job_results.close_deployment_results(conn, [], "excluded", "Job cancelled"), 0)
        self.assertEqual(await self.deployment_state(deployment),
                         ("completed", {self.node: ("excluded", "Job cancelled")}))


if __name__ == "__main__":
    unittest.main()
