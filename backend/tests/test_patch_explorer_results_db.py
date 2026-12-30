"""The results of installations from the Patch Explorer on a real TimescaleDB (TEST_DATABASE_URL must permit CREATE DATABASE).
Its jobs name their updates by KB number, not by catalog ID: each answer of an agent must still end the deployment's results,
and the ones an older version left open are written once at the upgrade."""
import json
import os
import unittest
from datetime import datetime, timedelta, timezone

import job_results
import update_settings
from auth import CurrentUser
from routers import jobs as jobs_router
from routers import patch_explorer, patches
from tests.test_patch_flow_db import V081_RESULTS, PatchDb

ADMIN = CurrentUser("u-1", "admin", ["*"], True)
DB = unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
END = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)


def answer(outcomes: dict) -> str:
    return "=== MAIN COMMAND ===\n" + json.dumps({"installed": [], "failed": [], "outcomes": {k: {"outcome": o} for k, o in outcomes.items()}})


class ExplorerDb(PatchDb):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await update_settings.ensure_schema(self.pool)
        await patches.ensure_schema(self.pool)
        self.a, self.b = self.ok_kb, "KB5000009"
        async with self.pool.acquire() as conn:
            self.id_a = self.ok
            self.id_b = str(await conn.fetchval("""INSERT INTO patch_catalog (kb_id, title, is_approved, approved_at)
                                                   VALUES ($1, 'second', true, NOW()) RETURNING id""", self.b))
            for patch in (self.id_a, self.id_b):
                await conn.execute("INSERT INTO patch_catalog_nodes (patch_id, node_id) VALUES ($1::uuid, $2)", patch, str(self.win[0]))

    async def deploy(self, *nodes, kbs=None) -> tuple:
        """A deployment made in the Patch Explorer: (its ID, the job instance per node)"""
        updates = [patch_explorer.DeployUpdate(node_id=str(n), update_id="-", kb_id=kb) for n in nodes or (self.win[0],) for kb in kbs or (self.a, self.b)]
        made = await patch_explorer.explorer_deploy(patch_explorer.DeployRequest(updates=updates), ADMIN)
        rows = await self.pool.fetch("""SELECT ji.id, ji.node_id FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
                                         WHERE j.command_data->>'deployment_id' = $1""", made["deployment_id"])
        return made["deployment_id"], {r["node_id"]: str(r["id"]) for r in rows}

    async def result(self, instance: str, success=True, stdout="", **more) -> None:
        await jobs_router.submit_job_result(instance, {"success": success, "exitCode": 0 if success else 1, "stdout": stdout, **more}, self.pool)

    async def state(self, deployment: str, node=None) -> tuple:
        """(the deployment's status, the results of a node by KB)"""
        rows = await self.pool.fetch("""SELECT pc.kb_id, r.status FROM patch_deployment_results r JOIN patch_catalog pc ON pc.id = r.patch_id
                                         WHERE r.deployment_id = $1::uuid AND r.node_id = $2""", deployment, node or self.win[0])
        return (await self.pool.fetchval("SELECT status FROM patch_deployments WHERE id = $1::uuid", deployment), {r["kb_id"]: r["status"] for r in rows})

    async def entries(self) -> list:
        """The node's catalog entries of both updates"""
        return [await self.pool.fetchval("SELECT status FROM patch_catalog_nodes WHERE patch_id = $1::uuid AND node_id = $2", p, str(self.win[0]))
                for p in (self.id_a, self.id_b)]


@DB
class LiveResults(ExplorerDb):
    async def test_each_answer_ends_the_deployment(self):
        for outcome, result, entry in (("installed", "installed", "installed"), ("already_installed", "installed", "installed"),
                                       ("replaced", "excluded", "not_required"), ("not_offered", "excluded", "not_required"),
                                       ("failed", "failed", "failed"), ("postponed", "failed", "failed"), ("not_started", "failed", "failed")):
            with self.subTest(outcome=outcome):
                deployment, runs = await self.deploy()
                self.assertEqual(await self.state(deployment), ("pending", {self.a: "pending", self.b: "pending"}))
                await self.result(runs[str(self.win[0])], result != "failed", answer({self.a: "installed", self.b: outcome}))
                self.assertEqual(await self.state(deployment), ("completed", {self.a: "installed", self.b: result}))
                self.assertEqual(await self.entries(), ["installed", entry])

    async def test_a_job_the_agent_cancelled(self):
        for stdout, first in ((answer({self.a: "installed", self.b: "cancelled"}), "installed"), ("", "excluded")):
            with self.subTest(answered=bool(stdout)):
                deployment, runs = await self.deploy()
                await self.result(runs[str(self.win[0])], False, stdout, cancelled=True)
                self.assertEqual(await self.state(deployment), ("completed", {self.a: first, self.b: "excluded"}))

    async def test_a_job_without_an_answer_per_update(self):
        for success, result in ((True, "installed"), (False, "failed")):
            with self.subTest(success=success):
                deployment, runs = await self.deploy()
                await self.result(runs[str(self.win[0])], success)
                self.assertEqual(await self.state(deployment), ("completed", {self.a: result, self.b: result}))

    async def test_it_completes_with_the_last_node(self):
        deployment, runs = await self.deploy(self.win[0], self.win[1])
        good = answer({self.a: "installed", self.b: "installed"})
        await self.result(runs[str(self.win[0])], True, good)
        self.assertEqual((await self.state(deployment))[0], "pending")
        self.assertEqual((await self.state(deployment, self.win[1]))[1], {self.a: "pending", self.b: "pending"})
        await self.result(runs[str(self.win[1])], True, good)
        self.assertEqual((await self.state(deployment))[0], "completed")

    async def test_what_the_server_left_out_was_not_installed(self):
        deployment, runs = await self.deploy()
        await self.pool.execute("""UPDATE patch_deployment_results SET status = 'excluded', error_message = $1
                                    WHERE deployment_id = $2::uuid AND patch_id = $3::uuid""", update_settings.LEFT_OUT, deployment, self.id_b)
        await self.result(runs[str(self.win[0])], True, answer({self.a: "installed"}))
        self.assertEqual(await self.state(deployment), ("completed", {self.a: "installed", self.b: "excluded"}))
        self.assertEqual(await self.entries(), ["installed", "detected"])

    async def test_a_job_that_names_updates_both_ways(self):
        deployment, runs = await self.deploy()
        await self.pool.execute("UPDATE jobs SET command_data = command_data || jsonb_build_object('patches', $1::jsonb, 'kb_ids', $2::jsonb) "
                                "WHERE command_data->>'deployment_id' = $3", json.dumps([self.id_a]), json.dumps([self.b.lower()]), deployment)
        await self.result(runs[str(self.win[0])], False, answer({self.a: "failed", self.b: "installed"}))
        self.assertEqual(await self.state(deployment), ("completed", {self.a: "failed", self.b: "installed"}))

    async def test_an_installation_without_a_deployment_writes_no_results(self):
        self.assertEqual(await job_results.deployment_patches(self.pool, None, str(self.win[0]), {"kb_ids": [self.a]}), [])


@DB
class Repair(ExplorerDb):
    async def left_open(self, status: str, stdout=None, outcomes=None) -> str:
        """A deployment as the version before left it: its job ended, its results are still pending"""
        deployment, runs = await self.deploy()
        run = runs[str(self.win[0])]
        await self.pool.execute("UPDATE job_instances SET status = $2, stdout = $3, completed_at = $4 WHERE id = $1::uuid", run, status, stdout, END)
        for kb, outcome in (outcomes or {}).items():
            await self.pool.execute("INSERT INTO patch_install_outcomes (node_id, instance_id, kb_id, outcome) VALUES ($1, $2::uuid, $3, $4)",
                                    self.win[0], run, kb, outcome)
        return deployment

    async def start(self) -> None:
        async with self.pool.acquire() as conn:
            await job_results.repair_explorer_deployments_once(conn)

    async def test_what_the_stored_data_says_is_written_and_nothing_else(self):
        await self.pool.execute("DELETE FROM maintenance_once WHERE name = $1", job_results.EXPLORER_REPAIR)
        both = {self.a: "installed", self.b: "replaced"}
        cases = [(await self.left_open("success", outcomes=both), "completed", "installed", "excluded"),
                 (await self.left_open("success", answer(both)), "completed", "installed", "excluded"),
                 (await self.left_open("failed", outcomes={self.a: "installed", self.b: "failed"}), "completed", "installed", "failed"),
                 (await self.left_open("failed"), "completed", "failed", "failed"),
                 (await self.left_open("cancelled"), "completed", "excluded", "excluded"),
                 (await self.left_open("success", outcomes={self.a: "installed"}), "pending", "installed", "pending"),  # nobody knows about b
                 (await self.left_open("success"), "pending", "pending", "pending"),
                 (await self.left_open("running"), "pending", "pending", "pending")]
        entries = await self.entries()
        with self.assertLogs("job_results", "INFO") as log:
            await self.start()
        self.assertIn("11 results written from their finished jobs, 5 deployments completed, 3 results left open", log.output[0])
        for n, (deployment, status, a, b) in enumerate(cases):
            with self.subTest(case=n):
                self.assertEqual(await self.state(deployment), (status, {self.a: a, self.b: b}))
        self.assertEqual({r["completed_at"] for r in await self.pool.fetch("SELECT completed_at FROM patch_deployments WHERE status = 'completed'")}, {END})
        self.assertEqual(await self.entries(), entries)  # a later search knows better

    async def test_it_runs_once_and_a_second_time_changes_nothing(self):
        await self.pool.execute("DELETE FROM maintenance_once WHERE name = $1", job_results.EXPLORER_REPAIR)
        await self.left_open("success", outcomes={self.a: "installed", self.b: "installed"})
        await self.start()
        async with self.pool.acquire() as conn:
            self.assertEqual(await job_results.repair_explorer_deployments(conn), {"results": 0, "unclear": 0, "deployments": 0})
        later = await self.left_open("failed")
        await self.start()  # the next start: done already
        self.assertEqual((await self.state(later))[0], "pending")

    async def test_the_newest_run_counts_and_an_open_one_is_left_alone(self):
        for newest, status in (("success", "completed"), ("queued", "pending")):
            with self.subTest(newest=newest):
                deployment = await self.left_open("failed")
                run = await self.pool.fetchval("""
                    INSERT INTO job_instances (id, job_id, node_id, status, queued_at, completed_at, stdout)
                    SELECT gen_random_uuid(), j.id, $2, $3, NOW() + interval '1 hour', $4, $5 FROM jobs j WHERE j.command_data->>'deployment_id' = $1
                    RETURNING id""", deployment, str(self.win[0]), newest, END + timedelta(hours=1), answer({self.a: "installed", self.b: "installed"}))
                self.assertIsNotNone(run)
                async with self.pool.acquire() as conn:
                    await job_results.repair_explorer_deployments(conn)
                self.assertEqual((await self.state(deployment))[0], status)

    async def test_a_database_of_v081(self):
        """The upgrade makes the results' node IDs UUIDs and creates the outcomes' table first, then the repair runs"""
        deployment = await self.left_open("success", answer({self.a: "installed", self.b: "not_offered"}))
        rows = await self.pool.fetch("SELECT deployment_id, node_id::text AS node, patch_id FROM patch_deployment_results")
        await self.pool.execute(V081_RESULTS)
        await self.pool.execute("DROP TABLE patch_install_outcomes; DROP TABLE maintenance_once")
        await self.pool.executemany("INSERT INTO patch_deployment_results (deployment_id, node_id, patch_id) VALUES ($1, $2, $3)",
                                    [(r["deployment_id"], r["node"], r["patch_id"]) for r in rows])
        await patches.ensure_schema(self.pool)
        self.assertEqual(await self.state(deployment), ("completed", {self.a: "installed", self.b: "excluded"}))

    async def test_an_error_does_not_stop_the_start(self):
        await self.pool.execute("DELETE FROM maintenance_once WHERE name = $1", job_results.EXPLORER_REPAIR)
        await self.pool.execute("ALTER TABLE patch_install_outcomes RENAME TO gone")
        await self.left_open("success", answer({self.a: "installed", self.b: "installed"}))
        with self.assertLogs("job_results", "ERROR"):
            await self.start()
        await self.pool.execute("ALTER TABLE gone RENAME TO patch_install_outcomes")
        await self.start()
        self.assertEqual(await self.pool.fetchval("SELECT status FROM patch_deployments"), "completed")


del ExplorerDb, PatchDb
