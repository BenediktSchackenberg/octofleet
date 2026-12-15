"""Names of installed updates from Microsoft on the real schema (schema-full.sql plus the modules' tables): which KBs
need a name (candidates: one statement over the distinct KBs, real rows, every source that names a KB excluded), a run
that looks them up with a mocked client and stores them, the retry of not-found and failed ones, and the name a node gets
(its build and architecture). Nothing here calls Microsoft."""
import json
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import asyncpg
import httpx

import kb_titles
import msrc
from routers import inventory

ROOT = Path(__file__).parents[2]
FIXTURES = Path(__file__).parents[2] / "tests" / "api" / "fixtures" / "nvd" / "kb_titles"
CATALOG = "https://www.catalog.update.microsoft.com/Search.aspx?q="
SUPPORT = "https://support.microsoft.com/help/"


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class KbTitlesOnTheSchema(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "kbtitles_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((ROOT / "backend/schema-full.sql").read_text())
            await msrc.ensure_schema(conn)
        await inventory.ensure_schema(self.pool)
        await kb_titles.ensure_schema(self.pool)  # idempotent over schema-full.sql's tables

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def seed(self, conn):
        async def node(name, build=None, cpu=None):
            nid = await conn.fetchval("INSERT INTO nodes (node_id, hostname, os_name, os_build) VALUES ($1, $1,"
                                      " 'Microsoft Windows 11 Pro', $2) RETURNING id", name, build)
            if cpu is not None:
                await conn.execute("INSERT INTO hardware_current (node_id, cpu) VALUES ($1, $2::jsonb)", nid, json.dumps(cpu))
            return nid

        a = await node("SRV-01", "26200.7462", {"name": "Snapdragon X", "architecture": "ARM64"})
        b = await node("SRV-02", "26100.4652", [{"name": "Xeon", "architecture": "x64"}, {"name": "Xeon", "architecture": "x64"}])

        async def hotfix(nid, kb, title=None):
            await conn.execute("INSERT INTO hotfixes_current (node_id, kb_id, title) VALUES ($1, $2, $3)", nid, kb, title)

        for nid in (a, b):
            await hotfix(nid, "KB5050575")                         # no name anywhere: wanted
            await hotfix(nid, "KB5143579")                         # wanted (the catalog has it)
            await hotfix(nid, "KB5000001")                         # named by a history entry (another node)
            await hotfix(nid, "KB5000002")                         # named by the patch catalog
            await hotfix(nid, "KB5000003")                         # known to MSRC
        await hotfix(a, "KB5000004", "Servicing Stack 10.0.26100.9971")   # the agent's package title on every node
        await hotfix(a, "KB5000005", "Package title")                       # titled on one node, not on the other: wanted
        await hotfix(b, "KB5000005")
        await hotfix(b, "KB9999991")                                        # wanted (Microsoft does not know it)
        await hotfix(b, "Update-1")                                         # not a KB number
        await conn.execute("INSERT INTO update_history (node_id, update_id, kb_id, title) VALUES ($1, 'u1', 'KB5000001',"
                           " 'Update for Windows (KB5000001)')", b)
        await conn.execute("INSERT INTO patch_catalog (kb_id, title) VALUES ('KB5000002', 'Some update (KB5000002)')")
        await conn.execute("INSERT INTO msrc_documents (id) VALUES ('2026-Dec')")
        await conn.execute("INSERT INTO msrc_windows_fixes (document_id, cve_id, product_id, kb, fixed_revision)"
                           " VALUES ('2026-Dec', 'CVE-2026-0001', '12390', '5000003', 1)")
        return a, b

    def client(self):
        routes = {CATALOG + "KB5143579": (200, (FIXTURES / "catalog-KB5143579.html").read_text()),
                  CATALOG + "KB5050575": (200, (FIXTURES / "catalog-none.html").read_text()),
                  SUPPORT + "5050575": (200, (FIXTURES / "support-KB5050575.html").read_text()),
                  CATALOG + "KB5000005": (503, "busy"), SUPPORT + "5000005": (503, "busy"),
                  CATALOG + "KB9999991": (200, (FIXTURES / "catalog-none.html").read_text()),
                  SUPPORT + "9999991": (404, "")}
        self.requests = []

        def handler(request):
            self.requests.append(str(request.url))
            status, body = routes[str(request.url)]
            return httpx.Response(status, text=body)
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def test_candidates_run_retry_and_names(self):
        now = datetime.now(timezone.utc)
        async with self.pool.acquire() as conn:
            a, b = await self.seed(conn)
            wanted = await kb_titles.candidates(conn, now)
            self.assertEqual(wanted, ["KB5000005", "KB5050575", "KB5143579", "KB9999991"])
            self.assertIn("KB5000004", kb_titles._seen)  # every reported KB is remembered for notice_untitled
            self.assertEqual(await kb_titles.candidates(conn, now, limit=2), ["KB5000005", "KB5050575"])

        async with self.client() as client:
            result = await kb_titles.run(self.pool, client, now, gap=0)
        self.assertEqual(result, {"looked_up": 4, "found": 2, "not_found": 1, "errors": 1, "more": False})
        # only KB numbers were sent
        self.assertTrue(all(u.startswith((CATALOG + "KB", SUPPORT)) for u in self.requests))

        async with self.pool.acquire() as conn:
            rows = {r["kb"]: r for r in await conn.fetch("SELECT * FROM kb_titles")}
            self.assertEqual({k: (r["status"], r["source"]) for k, r in rows.items()},
                             {"KB5143579": ("found", "catalog"), "KB5050575": ("found", "support"),
                              "KB9999991": ("not_found", None), "KB5000005": ("error", None)})
            self.assertIsNone(rows["KB5143579"]["retry_at"])
            self.assertEqual(len(json.loads(rows["KB5143579"]["entries"])), 6)
            self.assertAlmostEqual((rows["KB9999991"]["retry_at"] - now).total_seconds(), 7 * 86400, delta=120)
            self.assertAlmostEqual((rows["KB5000005"]["retry_at"] - now).total_seconds(), 3600, delta=120)
            self.assertIn("HTTP 503", rows["KB5000005"]["error"])

            # nothing due now; the failed one after its backoff, then twice as long; the not-found one after 7 days
            self.assertEqual(await kb_titles.candidates(conn, now), [])
            self.assertEqual(await kb_titles.candidates(conn, now + timedelta(hours=2)), ["KB5000005"])
            await kb_titles.store(conn, "KB5000005", {"status": "error", "title": None, "entries": [], "source": None,
                                                      "error": "again"}, now)
            again = await conn.fetchrow("SELECT attempts, retry_at FROM kb_titles WHERE kb = 'KB5000005'")
            self.assertEqual(again["attempts"], 2)
            self.assertAlmostEqual((again["retry_at"] - now).total_seconds(), 2 * 3600, delta=5)
            self.assertEqual(await kb_titles.candidates(conn, now + timedelta(days=8)), ["KB5000005", "KB9999991"])

            # the name a node gets: its build and architecture (ARM64 25H2; x64 24H2 from a two-socket list)
            arm = await kb_titles.titles_for(conn, ["KB5143579", "KB5050575", "KB9999991"], 26200, "arm64")
            self.assertEqual(arm["KB5143579"], {"title": "2026-12 Cumulative Update for Windows 11, version 25H2 for"
                                                         " arm64-based Systems (KB5143579) (26200.10251)", "source": "catalog"})
            self.assertTrue(arm["KB5050575"]["title"].startswith("KB5050575: Out of Box Experience update"))
            self.assertNotIn("KB9999991", arm)
            other = await kb_titles.titles_for(conn, ["KB5143579"], 22631, "x64")
            self.assertEqual(other["KB5143579"]["title"], "2026-12 Cumulative Update for Windows 11 (KB5143579)")

            status = await kb_titles.status(conn)
            self.assertEqual((status["found"], status["not_found"], status["errors"], status["enabled"]), (2, 1, 1, True))

    async def test_run_once_is_locked_and_recorded(self):
        async with self.pool.acquire() as holder:
            await holder.execute(f"SELECT pg_advisory_lock({kb_titles.LOCK_KEY})")
            # another process holds the lock: nothing is done, nothing is sent
            self.assertIsNone(await kb_titles.run_once(self.pool))
            await holder.execute(f"SELECT pg_advisory_unlock({kb_titles.LOCK_KEY})")
        async with self.pool.acquire() as conn:
            self.assertIsNone(await conn.fetchval("SELECT checked_at FROM kb_title_lookup_status"))

    async def test_setting_is_audited(self):
        await kb_titles.save_enabled(self.pool, False, "admin", None, None)
        async with self.pool.acquire() as conn:
            self.assertFalse(await kb_titles.load_enabled(conn))
            details = json.loads(await conn.fetchval("SELECT details FROM audit_log WHERE action = 'settings.kb_title_lookup'"))
            self.assertEqual((details["before"], details["after"]), ({"enabled": True}, {"enabled": False}))

    async def test_lookup_now_refuses_when_off_and_checks_the_list(self):
        async with self.client() as client:
            with self.assertRaises(ValueError):
                await kb_titles.lookup_now(self.pool, ["5050575"], client, gap=0)
            with self.assertRaises(ValueError):
                await kb_titles.lookup_now(self.pool, [f"KB50505{i:02d}" for i in range(11)], client, gap=0)
            await kb_titles.save_enabled(self.pool, False, "admin", None, None)
            with self.assertRaisesRegex(kb_titles.TurnedOff, "setting"):
                await kb_titles.lookup_now(self.pool, ["KB5050575"], client, gap=0)
            await kb_titles.save_enabled(self.pool, True, "admin", None, None)
            original, kb_titles.ENV_ENABLED = kb_titles.ENV_ENABLED, False
            try:
                with self.assertRaisesRegex(kb_titles.TurnedOff, "KB_TITLE_LOOKUP=off"):
                    await kb_titles.lookup_now(self.pool, ["KB5050575"], client, gap=0)
            finally:
                kb_titles.ENV_ENABLED = original
            self.assertEqual(self.requests, [])  # off: nothing was sent
            done = await kb_titles.lookup_now(self.pool, ["kb5050575"], client, gap=0)
            self.assertEqual([(r["kb"], r["status"], r["source"]) for r in done], [("KB5050575", "found", "support")])
