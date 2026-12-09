"""The agent release mirror's status row (agent_mirror.run_once / status / check_now) on a real database:
a check records what it did, a failed check keeps its error across an unchanged release (304), a rate limit
stores when GitHub may be asked again and holds back "Check now", and one process checks at a time."""
import asyncio
import logging
import os
import tempfile
import unittest
import uuid
from datetime import timedelta
from pathlib import Path
from unittest import mock

import asyncpg
import httpx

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
        await self.pool.execute("""CREATE TABLE system_settings (key TEXT PRIMARY KEY, value TEXT,
            updated_at TIMESTAMPTZ DEFAULT NOW(), updated_by TEXT)""")
        await self.pool.execute("""CREATE TABLE audit_log (id bigserial PRIMARY KEY, "timestamp" timestamptz DEFAULT now(),
            user_id uuid, action varchar(100) NOT NULL, resource_type varchar(50), resource_id varchar(255),
            details jsonb, ip_address inet)""")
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


    async def test_failing_streak_in_the_status_one_warning_then_info(self):
        offline = GitHub()
        def unreachable(request):
            raise httpx.ConnectError("[Errno -3] Temporary failure in name resolution")
        offline.handler = unreachable
        with self.assertLogs("agent_mirror", logging.DEBUG) as logs:
            for n in range(3):
                result = await self.run_once(offline, now=NOW + timedelta(minutes=15 * n))
                self.assertEqual((result["ran"], result["ok"]), (True, False))
            mirror = (await agent_mirror.status(self.pool))["mirror"]
            self.assertEqual(mirror["failed_checks"], 3)
            self.assertEqual(mirror["failing_since"], NOW.isoformat())
            self.assertTrue(mirror["error"].startswith("GitHub not reachable: ConnectError"))
            result = await self.run_once(GitHub(), now=NOW + timedelta(hours=1))
            self.assertEqual((result["ran"], result["ok"]), (True, True))
        warnings = [r for r in logs.records if r.levelno == logging.WARNING]
        infos = [r.getMessage() for r in logs.records if r.levelno == logging.INFO]
        self.assertEqual(len(warnings), 1)
        self.assertIn("GitHub not reachable", warnings[0].getMessage())
        self.assertTrue(any("GitHub reachable again (3 failed checks" in m for m in infos))
        mirror = (await agent_mirror.status(self.pool))["mirror"]
        self.assertEqual((mirror["failed_checks"], mirror["failing_since"], mirror["error"]), (0, None, None))

    async def test_streak_survives_a_restart_without_a_second_warning(self):
        offline = GitHub()
        def unreachable(request):
            raise httpx.ConnectError("unreachable")
        offline.handler = unreachable
        await self.run_once(offline)
        with self.assertNoLogs("agent_mirror", logging.WARNING):
            await self.run_once(offline, now=NOW + timedelta(minutes=15))
        row = await self.pool.fetchrow("SELECT failed_checks, failing_since FROM agent_release_mirror")
        self.assertEqual((row["failed_checks"], row["failing_since"]), (2, NOW))

    async def test_setting_saved_with_audit_and_read_once_per_check(self):
        user = uuid.uuid4()
        await agent_mirror.save_setting(self.pool, agent_mirror.Setting(False, 24), "admin", user, "10.0.0.5")
        async with self.pool.acquire() as conn:
            self.assertEqual(await agent_mirror.load_setting(conn), agent_mirror.Setting(False, 24))
        audit = await self.pool.fetchrow("SELECT user_id, action, resource_id, details::text, ip_address::text FROM audit_log")
        self.assertEqual((audit["user_id"], audit["action"], audit["resource_id"]),
                         (user, "settings.agent_release_mirror", "agent_release_mirror"))
        self.assertIn('"before": {"enabled": true, "interval_hours": 1}', audit["details"])
        self.assertIn('"after": {"enabled": false, "interval_hours": 24}', audit["details"])
        status = await agent_mirror.status(self.pool)
        self.assertEqual((status["enabled"], status["env_off"], status["setting"]),
                         (False, False, {"enabled": False, "interval_hours": 24}))
        github = GitHub()
        result = await self.run_once(github)
        self.assertEqual((result["ran"], result["reason"]), (False, "disabled"))
        self.assertEqual(github.requests, [])
        self.assertEqual((await agent_mirror.check_now(self.pool))["reason"], "disabled")

    async def test_setting_change_wakes_the_scheduler(self):
        await agent_mirror.save_setting(self.pool, agent_mirror.Setting(False, 1), "admin", None, None)
        calls = []

        async def run_check(pool):
            calls.append(1)
            await pool.execute("UPDATE agent_release_mirror SET checked_at = now()")
            return {"ran": True, "ok": True}

        task = asyncio.create_task(agent_mirror.worker(self.pool, start_delay=0, run_check=run_check))
        try:
            await asyncio.sleep(0.5)
            self.assertEqual(calls, [])
            self.assertIsNone(await self.pool.fetchval("SELECT next_check_at FROM agent_release_mirror"))
            await agent_mirror.save_setting(self.pool, agent_mirror.Setting(True, 6), "admin", None, None)
            for _ in range(100):
                if calls and await self.pool.fetchval("SELECT next_check_at FROM agent_release_mirror"):
                    break
                await asyncio.sleep(0.05)
            self.assertEqual(len(calls), 1)  # at once, not after POLL_SECONDS
            next_at = await self.pool.fetchval("SELECT next_check_at - checked_at FROM agent_release_mirror")
            self.assertEqual(next_at, timedelta(hours=6))
            self.assertIsNotNone((await agent_mirror.status(self.pool))["mirror"]["next_check_at"])
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":
    unittest.main()
