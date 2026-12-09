"""The agent release mirror's status row (agent_mirror.run_once / status / check_now) on a real database:
a check records what it did, a failed check keeps its error across an unchanged release (304), a rate limit
stores when GitHub may be asked again and holds back "Check now", and one process checks at a time."""
import asyncio
import os
import tempfile
import unittest
import uuid
from datetime import timedelta
from pathlib import Path
from unittest import mock

import asyncpg

import agent_mirror
import routers.agent_releases as agent_releases
from tests.test_agent_mirror import NOW, SIGNED, GitHub, osslsigncode


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class MirrorStatusDb(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin_conn = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "mirror_" + uuid.uuid4().hex
        await self.admin_conn.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        await agent_mirror.ensure_schema(self.pool)
        await agent_mirror.ensure_schema(self.pool)  # twice: startup runs it on every start
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.admin, self.mirror = root / "admin", root / "mirror"
        self.admin.mkdir()
        self.mirror.mkdir()
        self.patches = [mock.patch.object(agent_releases, "AGENT_RELEASES_DIR", self.admin),
                        mock.patch.object(agent_releases, "AGENT_MIRROR_DIR", self.mirror),
                        mock.patch.object(agent_mirror, "ENABLED", True)]
        for patch in self.patches:
            patch.start()
        agent_mirror._github_cache.clear()

    async def asyncTearDown(self):
        for patch in self.patches:
            patch.stop()
        self.tmp.cleanup()
        await self.pool.close()
        await self.admin_conn.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin_conn.close()

    async def run_once(self, github: GitHub, run=SIGNED, force=False, now=NOW):
        return await agent_mirror.run_once(self.pool, force=force, client_factory=github.client,
                                           folder=self.mirror, now=now, run=run)

    async def test_check_records_status_and_serves(self):
        github = GitHub()
        result = await self.run_once(github)
        self.assertEqual((result["ran"], result["ok"]), (True, True))
        status = await agent_mirror.status(self.pool)
        self.assertEqual(status["served"]["msi"]["version"], "0.9.8")
        self.assertEqual(status["served"]["msi"]["source"], "mirror")
        self.assertEqual(status["github"]["version"], "0.9.8")
        self.assertEqual(status["github"]["newer_than_served"], [])
        self.assertIsNone(status["mirror"]["error"])
        self.assertFalse(status["mirror"]["running"])
        self.assertEqual(sorted(h["file"] for h in status["mirror"]["held"]),
                         ["OctofleetAgent-v0.9.8.msi", "OctofleetAgent-v0.9.8.zip"])
        self.assertEqual(await agent_mirror.github_version(self.pool), "0.9.8")
        # the next hourly check sends the ETag: one request, nothing downloaded
        github.requests.clear()
        await self.run_once(github, now=NOW + timedelta(hours=1))
        self.assertEqual(len(github.requests), 1)
        self.assertEqual(github.requests[0].headers.get("if-none-match"), github.etag)

    async def test_failed_check_keeps_its_error_on_304_and_check_now_retries(self):
        github = GitHub()
        result = await self.run_once(github, run=osslsigncode((1, "Failed\n", "")))
        self.assertFalse(result["ok"])
        status = await agent_mirror.status(self.pool)
        self.assertIn("no valid signature", status["mirror"]["error"])
        self.assertEqual(status["served"]["msi"], None)
        self.assertEqual(status["github"]["newer_than_served"], ["msi"])
        # unchanged release: no new download of the rejected MSI, the error stays
        github.requests.clear()
        await self.run_once(github, run=osslsigncode((1, "Failed\n", "")), now=NOW + timedelta(hours=1))
        self.assertEqual(github.downloads(), [])
        self.assertIn("no valid signature", (await agent_mirror.status(self.pool))["mirror"]["error"])
        # "Check now" asks without the ETag and tries again
        result = await self.run_once(github, force=True, now=NOW + timedelta(hours=2))
        self.assertTrue(result["ok"])
        status = await agent_mirror.status(self.pool)
        self.assertIsNone(status["mirror"]["error"])
        self.assertEqual(status["served"]["msi"]["version"], "0.9.8")

    async def test_rate_limit_is_stored_and_respected(self):
        github = GitHub()
        github.status, github.headers = 429, {"retry-after": "600"}
        result = await self.run_once(github)
        self.assertEqual(result["retry_after"], NOW + timedelta(seconds=600))
        github.status = None
        github.requests.clear()
        result = await self.run_once(github, now=NOW + timedelta(seconds=60))
        self.assertEqual((result["ran"], github.requests), (False, []))
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE agent_release_mirror SET retry_after = NOW() + interval '10 minutes'")
        started = await agent_mirror.check_now(self.pool)
        self.assertEqual((started["started"], started["reason"]), (False, "rate_limited"))
        status = await agent_mirror.status(self.pool)
        self.assertIn("rate limit", status["mirror"]["error"])

    async def test_one_process_at_a_time(self):
        async with self.pool.acquire() as conn:
            await conn.fetchval(f"SELECT pg_advisory_lock({agent_mirror.LOCK_KEY})")
            github = GitHub()
            result = await self.run_once(github)
            self.assertEqual((result["ran"], github.requests), (False, []))
            await conn.fetchval(f"SELECT pg_advisory_unlock({agent_mirror.LOCK_KEY})")

    async def test_check_now_while_running(self):
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE agent_release_mirror SET running_since = NOW()")
        started = await agent_mirror.check_now(self.pool)
        self.assertEqual((started["started"], started["reason"]), (False, "running"))
        self.assertTrue((await agent_mirror.status(self.pool))["mirror"]["running"])

    async def test_github_unreachable_is_recorded(self):
        github = GitHub()
        def handler(request):
            raise asyncio.TimeoutError()
        github.handler = handler
        result = await self.run_once(github)
        self.assertFalse(result["ok"])
        self.assertIn("GitHub not reachable", (await agent_mirror.status(self.pool))["mirror"]["error"])


if __name__ == "__main__":
    unittest.main()
