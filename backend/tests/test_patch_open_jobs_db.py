"""GET /api/v1/patches/open-jobs/{node} on a real TimescaleDB (TEST_DATABASE_URL must permit CREATE DATABASE):
what counts as an unfinished update search or installation of a node, and payloads of any shape."""
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock

import asyncpg
from fastapi import HTTPException

import job_failures
from routers import patches
from routers.patches import _update_job_items


class UpdateJobItems(unittest.TestCase):
    def test_windows_kb_ids_and_linux_package_objects(self):
        self.assertEqual(_update_job_items({"kb_ids": ["KB5001", "KB5002"]}), (False, ["KB5001", "KB5002"]))
        # the server stores Linux packages as {"name", "version"}; apt's name:arch is listed by name
        self.assertEqual(_update_job_items({"packages": [{"name": "openssl", "version": "3.5.1-1"},
                                                         {"name": "libc6:i386", "version": "2.41-1"},
                                                         {"name": "libc6:amd64", "version": "2.41-1"}]}),
                         (False, ["openssl", "libc6"]))
        self.assertEqual(_update_job_items({"all": True}), (True, []))

    def test_one_bad_entry_does_not_lose_the_others(self):
        self.assertEqual(_update_job_items({"packages": [42, None, {"name": 7}, {"version": "1"}, "", " curl ",
                                                         {"name": "openssl"}, ["x"]]}), (False, ["curl", "openssl"]))
        self.assertEqual(_update_job_items({"kb_ids": "KB5001"}), (True, []))

    def test_payload_that_is_not_an_object_means_all(self):
        for data in (None, "x", [], 5, {"packages": None}):
            self.assertEqual(_update_job_items(data), (True, []), data)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class OpenUpdateJobs(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "openjobs_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name,
                                              min_size=1, max_size=2)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
            self.node = str(await conn.fetchval(
                "INSERT INTO nodes (node_id, hostname) VALUES ('agent-a', 'app-server-01') RETURNING id"))
            self.other = str(await conn.fetchval(
                "INSERT INTO nodes (node_id, hostname) VALUES ('agent-b', 'db-server-02') RETURNING id"))
        await job_failures.ensure_schema(self.pool)
        self.patch = mock.patch.object(patches, "get_pool", return_value=self.pool)
        self.patch.start()

    async def asyncTearDown(self):
        self.patch.stop()
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def add_run(self, node: str, command_type: str, status: str, command_data: str = "{}",
                  started_hours_ago: float | None = None, scheduled: str | None = None, expires: str | None = None) -> str:
        async with self.pool.acquire() as conn:
            job = await conn.fetchval("""
                INSERT INTO jobs (name, target_type, command_type, command_data, scheduled_at, expires_at)
                VALUES ('job', 'device', $1, $2::jsonb, NOW() + $3::text::interval, NOW() + $4::text::interval) RETURNING id""",
                command_type, command_data, scheduled, expires)
            await conn.execute("""
                INSERT INTO job_instances (job_id, node_id, status, started_at, updated_at)
                VALUES ($1, $2, $3, NOW() - make_interval(secs => $4), NOW() - make_interval(secs => $4))""",
                job, node, status, (started_hours_ago or 0) * 3600)
        return str(job)

    async def ids(self, ref=None):
        return [j["job_id"] for j in (await patches.get_open_update_jobs(ref or self.node))["jobs"]]

    async def test_only_unfinished_update_runs_of_this_node(self):
        pending = await self.add_run(self.node, "patch_install", "pending", '{"kb_ids": ["KB5001"]}')
        queued = await self.add_run(self.node, "patch_scan", "queued")
        running = await self.add_run(self.node, "patch_install", "running", started_hours_ago=2)
        for status in ("success", "failed", "cancelled", "expired"):
            await self.add_run(self.node, "patch_install", status)
        await self.add_run(self.node, "script", "running")
        await self.add_run(self.other, "patch_install", "running")
        self.assertCountEqual(await self.ids(), [pending, queued, running])
        # the agent ID and the hostname name the same node
        self.assertCountEqual(await self.ids("agent-a"), [pending, queued, running])
        self.assertCountEqual(await self.ids("app-server-01"), [pending, queued, running])

    async def test_older_rows_that_hold_the_agent_id(self):
        job = await self.add_run("agent-a", "patch_install", "running")
        self.assertEqual(await self.ids(), [job])

    async def test_running_longer_than_any_agent_allows_is_not_open(self):
        """the agent was restarted and never reported: the buttons must not stay busy for good"""
        recent = await self.add_run(self.node, "patch_install", "running", started_hours_ago=24)
        await self.add_run(self.node, "patch_install", "running", started_hours_ago=26)
        self.assertEqual(await self.ids(), [recent])

    async def test_pending_runs_the_agent_will_not_fetch(self):
        due = await self.add_run(self.node, "patch_scan", "pending", scheduled="-1 hour", expires="1 hour")
        await self.add_run(self.node, "patch_scan", "pending", scheduled="1 hour")
        await self.add_run(self.node, "patch_scan", "pending", expires="-1 hour")
        # a run the agent already has keeps counting after its job expired
        started = await self.add_run(self.node, "patch_scan", "running", expires="-1 hour")
        self.assertCountEqual(await self.ids(), [due, started])

    async def test_payload_of_any_shape_never_fails_the_list(self):
        for data in ('"text"', "[1, 2]", "null", '{"packages": [{"name": 5}, "curl"]}', '{"kb_ids": {"a": 1}}'):
            await self.add_run(self.node, "patch_install", "pending", data)
        jobs = (await patches.get_open_update_jobs(self.node))["jobs"]
        self.assertEqual(len(jobs), 5)
        self.assertEqual(sorted(tuple(j["items"]) for j in jobs), [(), (), (), (), ("curl",)])

    async def test_at_most_20_newest_first(self):
        for _ in range(25):
            await self.add_run(self.node, "patch_scan", "pending")
        async with self.pool.acquire() as conn:
            newest = [str(r["job_id"]) for r in await conn.fetch(
                "SELECT job_id FROM job_instances ORDER BY queued_at DESC, id LIMIT 20")]
        self.assertEqual(await self.ids(), newest)

    async def test_unknown_node_is_404(self):
        for ref in (str(uuid.uuid4()), "no-such-node", "x' OR '1'='1"):
            with self.assertRaises(HTTPException) as caught:
                await patches.get_open_update_jobs(ref)
            self.assertEqual(caught.exception.status_code, 404)
