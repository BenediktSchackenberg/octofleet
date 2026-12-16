"""No silent stop: an AD scan whose process restarted is ended at once with a reason, one that hangs after the max
run time too; a method that fails three times in a row raises one alert until it succeeds again; the status keeps
how long the last run took. TEST_DATABASE_URL must permit CREATE DATABASE."""
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock

import asyncpg

import agentless_discovery
import discovery_status


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class Reliability(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "drel_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (discovery_status, agentless_discovery):
            await module.ensure_schema(self.pool)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def source(self, conn, name, owner, started):
        return await conn.fetchval("""INSERT INTO discovery_sources (name, domain, base_dns, running, running_owner, running_started_at)
                                      VALUES ($1, 'example.com', '{}', true, $2, now() - $3::text::interval) RETURNING id""",
                                   name, owner, started)

    async def test_a_lost_scan_is_ended_with_its_reason(self):
        host, pid = agentless_discovery.OWNER.split(":")[:2]
        async with self.pool.acquire() as conn:
            restarted = await self.source(conn, "Restarted", f"{host}:{pid}:00000000", "5 minutes")
            hanging = await self.source(conn, "Hanging", "other-host:7:abcd", "5 hours")
            alive = await self.source(conn, "Alive", "other-host:8:abcd", "5 minutes")
            mine = await self.source(conn, "Mine", agentless_discovery.OWNER, "5 minutes")
            await agentless_discovery.release_stuck_scans(conn)
            rows = {r["id"]: r for r in await conn.fetch("SELECT id, running, last_error FROM discovery_sources")}
            status = {r["method"]: r for r in await conn.fetch("SELECT method, ok, last_error FROM discovery_method_status")}
        self.assertEqual(rows[restarted]["last_error"], "the scan was interrupted by a backend restart; the next scan runs on schedule")
        self.assertRegex(rows[hanging]["last_error"], r"^the scan did not finish within 4 hours \(started \d{4}-\d\d-\d\d \d\d:\d\d UTC\)")
        self.assertEqual((rows[restarted]["running"], rows[hanging]["running"], rows[alive]["running"], rows[mine]["running"]),
                         (False, False, True, True))
        self.assertFalse(status[f"ad:{hanging}"]["ok"])
        self.assertNotIn(f"ad:{alive}", status)

    async def test_three_failures_in_a_row_alert_once_until_a_run_succeeds(self):
        sent = []

        async def trigger(_pool, event, data):
            sent.append((event, data))

        with mock.patch("alert_notify.trigger_alert", trigger):
            for attempt in range(5):
                async with self.pool.acquire() as conn:
                    await discovery_status.record(conn, "probe", error="RuntimeError: example", duration=12.5)
                await discovery_status.alert_failing(self.pool)
                self.assertEqual(len(sent), 0 if attempt < 2 else 1)
            self.assertEqual(sent[0][0], "discovery_method_failing")
            self.assertEqual(sent[0][1]["failures"], 3)
            self.assertIn("probe failed 3 times in a row: RuntimeError: example", sent[0][1]["message"])

            async with self.pool.acquire() as conn:
                await discovery_status.record(conn, "probe", counts={"hits": 1}, duration=3.0)
                row = await conn.fetchrow("SELECT failures, alerted_at, last_duration_seconds FROM discovery_method_status WHERE method = 'probe'")
                self.assertEqual((row["failures"], row["alerted_at"], row["last_duration_seconds"]), (0, None, 3.0))
                for _ in range(3):
                    await discovery_status.record(conn, "probe", error="RuntimeError: again")
            await discovery_status.alert_failing(self.pool)
        self.assertEqual(len(sent), 2)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class DomainControllers(unittest.IsolatedAsyncioTestCase):
    """A DC of an AD source has a status of its own (the same database setup as Reliability)"""
    asyncSetUp = Reliability.asyncSetUp
    asyncTearDown = Reliability.asyncTearDown

    async def test_a_dc_skipped_three_scans_in_a_row_alerts_once_by_name_and_recovers(self):
        sent = []

        async def trigger(_pool, event, data):
            sent.append((event, data))
        async with self.pool.acquire() as conn:
            source = await conn.fetchval("""INSERT INTO discovery_sources (name, host, base_dns, domain)
                                            VALUES ('Example', NULL, ARRAY['DC=example,DC=com'], 'example.com') RETURNING id""")
        with mock.patch("alert_notify.trigger_alert", trigger):
            for attempt in range(4):
                async with self.pool.acquire() as conn:
                    # the scan works through DC-02 each time; DC-01 is skipped (port 636 closed)
                    await discovery_status.record(conn, f"ad:{source}", counts={"computers": 10, "dc": "dc-02.example.com"})
                    await agentless_discovery.record_dcs(conn, source, [("DC-01.example.com", "port 636 is closed")], "dc-02.example.com")
                await discovery_status.alert_failing(self.pool)
                self.assertEqual(len(sent), 0 if attempt < 2 else 1)
        self.assertIn("domain controller dc-01.example.com of AD source Example failed 3 times in a row: port 636 is closed",
                      sent[0][1]["message"])
        status = (await discovery_status.discovery_status(db=self.pool, _user=None))["methods"]
        methods = [m["method"] for m in status]
        at = methods.index(f"ad:{source}")
        self.assertEqual(methods[at + 1], f"addc:{source}:dc-01.example.com")  # right after its source
        self.assertNotIn(f"addc:{source}:dc-02.example.com", methods)  # answered, never failed: nothing to read
        self.assertEqual((status[at + 1]["dc"], status[at + 1]["name"], status[at + 1]["ok"]), ("dc-01.example.com", "Example", False))
        # DC-01 answers again: its status is ok, the failure count starts from 0
        async with self.pool.acquire() as conn:
            await agentless_discovery.record_dcs(conn, source, [], "DC-01.example.com")
            row = await conn.fetchrow("SELECT ok, failures, alerted_at FROM discovery_method_status WHERE method = $1",
                                      f"addc:{source}:dc-01.example.com")
        self.assertEqual((row["ok"], row["failures"], row["alerted_at"]), (True, 0, None))
