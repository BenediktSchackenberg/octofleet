"""PR 517 round 4 - a vulnerability scan checks Microsoft's data first, on a real TimescaleDB (TEST_DATABASE_URL
must permit CREATE DATABASE); Microsoft's API is a mocked HTTP transport.

- A scan of a Windows node (POST /vulnerabilities/scan?node=) and a fleet scan run the MSRC check first: one GET
  of /updates, then a download only of the due documents; the scanned node's cache has the new CVEs when the scan
  is reported finished. A scan of a Linux node does not check.
- A check younger than 10 minutes is reused (no request); while another check holds the lock the scan waits for
  it, bounded.
- A failed check leaves the scan completed, with the error in the scan record; MSRC_SYNC=off skips it.
- The node's vulnerability tab gets Microsoft's data (newest month, last check, error) for Windows nodes only.
The fixtures create the tables they read (schema-full.sql, the vulnerability and MSRC schema)."""
import asyncio
import json
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import asyncpg
import httpx
from fastapi import BackgroundTasks

import msrc
import node_removal
import vulnerability
import vulnerability_cache
from auth import CurrentUser
from routers import vulnerabilities as router

FIXTURE = Path(__file__).parent / "fixtures" / "msrc_2026_oct_trimmed.json"
ADMIN = CurrentUser("system", "admin", ["settings:write"], False)
OCTOBER = {"ID": "2026-Oct", "DocumentTitle": "October 2026 Security Updates", "InitialReleaseDate": "2026-10-13T07:00:00Z",
           "CurrentReleaseDate": "2026-11-24T01:27:08Z", "CvrfUrl": f"{msrc.MSRC_API_BASE}/cvrf/2026-Oct"}


class Microsoft:
    """Microsoft's API as an httpx transport: the list of documents and the October document, or an error."""

    def __init__(self):
        self.requests: list[str] = []
        self.status = 200
        self.headers: dict = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.url.path.rsplit("/", 1)[-1])
        if self.status != 200:
            return httpx.Response(self.status, headers=self.headers, request=request)
        if request.url.path.endswith("/updates"):
            return httpx.Response(200, json={"value": [OCTOBER]}, request=request)
        return httpx.Response(200, content=FIXTURE.read_bytes(), request=request)

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class ScanChecksMicrosoftData(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "msrcscan_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=4)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        await node_removal.ensure_schema_on(self.pool)
        await vulnerability.ensure_schema(self.pool)
        async with self.pool.acquire() as conn:
            self.windows = await conn.fetchval("""INSERT INTO nodes (node_id, hostname, os_name, os_version, os_build)
                VALUES ('mx-demo-01', 'mx-demo-01', 'Microsoft Windows Server 2025 Standard', '10.0.26100', '26100.1000')
                RETURNING id""")
            self.linux = await conn.fetchval("""INSERT INTO nodes (node_id, hostname, os_name, os_version, os_build)
                VALUES ('lnx-demo-01', 'lnx-demo-01', 'Ubuntu 24.04.3 LTS', '24.04', '6.8.0-150-generic') RETURNING id""")
        self.microsoft = Microsoft()
        self.patches = [mock.patch.object(router, "get_pool", return_value=self.pool),
                        mock.patch.object(msrc, "_new_client", self.microsoft.client),
                        mock.patch.object(msrc, "SYNC_ENABLED", True),
                        mock.patch.object(vulnerability_cache, "request_fleet_refresh")]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def scan(self, node=None) -> dict:
        """Start a scan as the API does and run it to the end (its background task); the scan record."""
        tasks = BackgroundTasks()
        started = await router.trigger_vulnerability_scan(tasks, None, None if node is None else str(node), ADMIN)
        if node is None:  # a fleet scan: no remediation jobs in this test
            tasks.tasks[0].args = tasks.tasks[0].args[:3] + (None,)
        await tasks()
        return await router.get_vulnerability_scan(started["scan_id"])

    async def cached_cves(self, node) -> int:
        async with self.pool.acquire() as conn:
            return await conn.fetchval("SELECT COALESCE(SUM(total), 0) FROM node_vulnerability_counts WHERE node_id = $1", node)

    async def test_a_windows_node_scan_checks_first_and_shows_the_new_cves(self):
        self.assertEqual(await self.cached_cves(self.windows), 0)
        scan = await self.scan(self.windows)
        self.assertEqual(scan["status"], "completed")
        self.assertEqual(self.microsoft.requests, ["updates", "2026-Oct"])
        part = scan["msrc"]
        self.assertEqual((part["downloaded"], part["newest_month"], part["error"], part["reused"], part["skipped"]),
                         (["2026-Oct"], "2026-10", None, False, None))
        self.assertIsNotNone(part["checked_at"])
        # the node's cache was rebuilt after the new document: its CVEs are there when the scan has finished
        self.assertGreater(await self.cached_cves(self.windows), 0)
        async with self.pool.acquire() as conn:
            status = await conn.fetchrow("SELECT succeeded_at, error FROM msrc_sync_status WHERE id = 1")
        self.assertIsNotNone(status["succeeded_at"])
        self.assertIsNone(status["error"])

    async def test_a_linux_node_scan_does_not_check(self):
        scan = await self.scan(self.linux)
        self.assertEqual(scan["status"], "completed")
        self.assertEqual(self.microsoft.requests, [])
        self.assertIsNone(scan["msrc"])

    async def test_a_fleet_scan_checks_first(self):
        scan = await self.scan()
        self.assertEqual(scan["status"], "completed")
        self.assertEqual(self.microsoft.requests, ["updates", "2026-Oct"])
        self.assertEqual(scan["msrc"]["downloaded"], ["2026-Oct"])

    async def test_a_recent_check_is_reused(self):
        await self.scan(self.windows)
        self.microsoft.requests.clear()
        second = await self.scan(self.windows)
        self.assertEqual(self.microsoft.requests, [])
        self.assertEqual((second["msrc"]["reused"], second["msrc"]["downloaded"], second["msrc"]["newest_month"]),
                         (True, [], "2026-10"))
        # older than 10 minutes: checked again - the list only, the document is not due again
        async with self.pool.acquire() as conn:
            await conn.execute("""UPDATE msrc_sync_status SET checked_at = checked_at - interval '11 minutes',
                succeeded_at = succeeded_at - interval '11 minutes' WHERE id = 1""")
        third = await self.scan(self.windows)
        self.assertEqual(self.microsoft.requests, ["updates"])
        self.assertEqual((third["msrc"]["reused"], third["msrc"]["downloaded"]), (False, []))

    async def test_a_failed_check_leaves_the_scan_completed(self):
        self.microsoft.status = 503
        scan = await self.scan(self.windows)
        self.assertEqual(scan["status"], "completed")
        self.assertIsNone(scan["error_message"])
        self.assertIn("503", scan["msrc"]["error"])
        self.assertIsNone(scan["msrc"]["newest_month"])
        async with self.pool.acquire() as conn:
            state = await msrc.data_state(conn)
        self.assertIn("503", state["error"])

    async def test_a_rate_limit_is_kept_until_microsoft_allows_it(self):
        # Microsoft answers 429 with an hour's Retry-After: the scan completes with the stored data, a readable
        # error and the time of the next try; scans before that time do not ask again, the tab says until when
        self.microsoft.status, self.microsoft.headers = 429, {"Retry-After": "3600"}
        scan = await self.scan(self.windows)
        self.assertEqual(scan["status"], "completed")
        self.assertEqual(scan["msrc"]["error"], "Microsoft's Security Update Guide is limiting requests (HTTP 429)")
        retry_at = datetime.fromisoformat(scan["msrc"]["retry_at"])
        self.assertAlmostEqual((retry_at - datetime.now(timezone.utc)).total_seconds(), 3600, delta=60)
        self.assertEqual(self.microsoft.requests, ["updates"])
        # past the 10-minute reuse: still no request before retry_at
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE msrc_sync_status SET checked_at = checked_at - interval '11 minutes' WHERE id = 1")
        second = await self.scan(self.windows)
        self.assertEqual(self.microsoft.requests, ["updates"])
        self.assertEqual((second["msrc"]["reused"], second["msrc"]["retry_at"]), (True, scan["msrc"]["retry_at"]))
        async with self.pool.acquire() as conn:
            state = await msrc.data_state(conn)
        self.assertEqual(state["retry_at"], scan["msrc"]["retry_at"])
        # retry_at has passed: the next scan asks again, and a success clears it
        self.microsoft.status = 200
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE msrc_sync_status SET retry_at = NOW() - interval '1 second' WHERE id = 1")
        third = await self.scan(self.windows)
        self.assertEqual(self.microsoft.requests, ["updates", "updates", "2026-Oct"])
        self.assertEqual((third["msrc"]["error"], third["msrc"]["retry_at"]), (None, None))
        async with self.pool.acquire() as conn:
            self.assertIsNone((await msrc.data_state(conn))["retry_at"])

    async def test_msrc_sync_off_skips_the_check(self):
        with mock.patch.object(msrc, "SYNC_ENABLED", False):
            scan = await self.scan(self.windows)
        self.assertEqual(scan["status"], "completed")
        self.assertEqual(self.microsoft.requests, [])
        self.assertEqual((scan["msrc"]["skipped"], scan["msrc"]["checked_at"], scan["msrc"]["error"]), ("off", None, None))

    async def test_the_scan_waits_for_the_running_sync(self):
        holder = await self.pool.acquire()
        await holder.fetchval(f"SELECT pg_advisory_lock({msrc.LOCK_KEY})")

        async def finish_the_timers_sync():
            await asyncio.sleep(1)
            await holder.execute("UPDATE msrc_sync_status SET checked_at = NOW(), succeeded_at = NOW(), error = NULL WHERE id = 1")
            await holder.execute(f"SELECT pg_advisory_unlock({msrc.LOCK_KEY})")

        with mock.patch.object(msrc, "SCAN_CHECK_LOCK_POLL_SECONDS", 0.2):
            _, scan = await asyncio.wait_for(asyncio.gather(finish_the_timers_sync(), self.scan(self.windows)), 60)
        await self.pool.release(holder)
        # the timer's sync had just finished: its result is used, no second request
        self.assertEqual(self.microsoft.requests, [])
        self.assertTrue(scan["msrc"]["reused"])

    async def test_the_wait_is_bounded(self):
        holder = await self.pool.acquire()
        await holder.fetchval(f"SELECT pg_advisory_lock({msrc.LOCK_KEY})")
        try:
            with mock.patch.object(msrc, "SCAN_CHECK_WAIT_SECONDS", 0.5), \
                    mock.patch.object(msrc, "SCAN_CHECK_LOCK_POLL_SECONDS", 0.1):
                scan = await asyncio.wait_for(self.scan(self.windows), 60)
        finally:
            await holder.execute(f"SELECT pg_advisory_unlock({msrc.LOCK_KEY})")
            await self.pool.release(holder)
        self.assertEqual(scan["status"], "completed")
        self.assertEqual(scan["msrc"]["error"], msrc.STILL_RUNNING)
        self.assertEqual(self.microsoft.requests, [])

    async def test_the_tab_gets_microsofts_data_for_windows_nodes(self):
        await self.scan(self.windows)
        windows = await vulnerability.get_node_vulnerability_groups(self.pool, str(self.windows))
        data = windows["microsoft_data"]
        self.assertEqual((data["enabled"], data["newest_month"], data["error"]), (True, "2026-10", None))
        self.assertEqual(data["current_month"], msrc._month_text(msrc.current_patch_month(datetime.now(timezone.utc))))
        self.assertLess(datetime.now(timezone.utc) - datetime.fromisoformat(data["checked_at"]), timedelta(minutes=5))
        linux = await vulnerability.get_node_vulnerability_groups(self.pool, str(self.linux))
        self.assertIsNone(linux["microsoft_data"])

    async def test_the_scan_record_stores_the_check_as_json(self):
        scan = await self.scan(self.windows)
        listed = await router.list_vulnerability_scans(10, str(self.windows))
        self.assertEqual(listed["scans"][0]["msrc"], scan["msrc"])
        async with self.pool.acquire() as conn:
            stored = json.loads(await conn.fetchval("SELECT msrc FROM vulnerability_scans WHERE id = $1", scan["id"]))
        self.assertEqual(stored["downloaded"], ["2026-Oct"])
