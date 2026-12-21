"""The discovery schedule on a real database: the neighbor report interval agents get with their policy, and the
recurring probe per subnet - queued when the probe window opens on its day, skipped while a run of its range is
queued or running, refused when it overlaps another schedule, moved when the window changes.
TEST_DATABASE_URL must permit CREATE DATABASE."""
import json
import os
import unittest
import uuid
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import asyncpg
from fastapi import HTTPException

import agentless_discovery
import client_push
import discovery_classify
import discovery_fingerprint
import discovery_status
import os_eol
import oui
import push_keys

ADMIN = SimpleNamespace(id=None, username="admin")
MONDAY = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)  # a Monday, noon UTC


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class DiscoverySchedule(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "dsched_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=4)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (discovery_status, oui, os_eol, agentless_discovery, discovery_fingerprint, client_push, push_keys,
                       discovery_classify):
            await module.ensure_schema(self.pool)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovery_probe_settings SET enabled = true")

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def test_the_report_interval_goes_to_the_agents_and_keeps_the_interface_patterns(self):
        policy = await agentless_discovery.neighbor_policy("node-01", db=self.pool, _user=None)
        self.assertEqual(policy["reportMinutes"], 60)  # the default, no row yet
        saved = await agentless_discovery.set_neighbor_settings(
            agentless_discovery.NeighborSettings(reportMinutes=30), db=self.pool, user=ADMIN)
        # the patterns were never set: still the defaults (also when they change in a later release)
        self.assertEqual(saved, {"skipInterfaces": list(agentless_discovery.discovery_junk.DEFAULT_SKIP_INTERFACES),
                                 "reportMinutes": 30})
        async with self.pool.acquire() as conn:
            self.assertIsNone(await conn.fetchval("SELECT skip_interfaces FROM discovery_neighbor_settings"))
        await agentless_discovery.set_neighbor_settings(
            agentless_discovery.NeighborSettings(skipInterfaces=["lab-*"]), db=self.pool, user=ADMIN)
        policy = await agentless_discovery.neighbor_policy("node-01", db=self.pool, _user=None)
        self.assertEqual((policy["skipInterfaces"], policy["reportMinutes"]), (["lab-*"], 30))
        # R6-6: one audit entry per real change - the same interval again writes none
        async with self.pool.acquire() as conn:
            def audits():
                return conn.fetch("""SELECT details FROM audit_log WHERE action = 'discovery_neighbor_settings.update'
                                     ORDER BY id""")
            self.assertEqual(len(await audits()), 2)
            for _ in range(3):
                await agentless_discovery.set_neighbor_settings(
                    agentless_discovery.NeighborSettings(reportMinutes=30, skipInterfaces=["lab-*"]), db=self.pool, user=ADMIN)
            self.assertEqual(len(await audits()), 2)
            await agentless_discovery.set_neighbor_settings(
                agentless_discovery.NeighborSettings(reportMinutes=15, skipInterfaces=["lab-*"]), db=self.pool, user=ADMIN)
            last = await audits()
            self.assertEqual(len(last), 3)
            details = last[-1]["details"]
            details = json.loads(details) if isinstance(details, str) else details
            self.assertEqual(details, {"reportMinutes": {"old": 30, "new": 15}})  # only what changed
        with self.assertRaises(ValueError):
            agentless_discovery.NeighborSettings(reportMinutes=5)
        with self.assertRaises(ValueError):
            agentless_discovery.NeighborSettings(reportMinutes=24 * 60 + 1)

    def test_the_next_run_is_the_start_of_the_window_on_its_day(self):
        no_window = {"window_start": None, "window_end": None, "window_days": None, "window_tz": "UTC"}
        self.assertEqual(agentless_discovery.next_probe_run(no_window, "daily", None, MONDAY),
                         datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc))
        window = {"window_start": time(22, 0), "window_end": time(5, 0), "window_days": [1, 2, 3, 4, 5],
                  "window_tz": "Europe/Berlin"}
        # Monday 22:00 in Berlin (21:00 UTC); Friday's window is the last of the week, then Monday again
        self.assertEqual(agentless_discovery.next_probe_run(window, "daily", None, MONDAY),
                         datetime(2026, 12, 14, 21, 0, tzinfo=timezone.utc))
        friday_night = datetime(2026, 12, 18, 21, 30, tzinfo=timezone.utc)
        self.assertEqual(agentless_discovery.next_probe_run(window, "daily", None, friday_night),
                         datetime(2026, 12, 21, 21, 0, tzinfo=timezone.utc))
        self.assertEqual(agentless_discovery.next_probe_run(window, "weekly", 3, MONDAY),
                         datetime(2026, 12, 16, 21, 0, tzinfo=timezone.utc))
        self.assertIsNone(agentless_discovery.next_probe_run(window, "weekly", 7, MONDAY))  # Sunday: no window

    async def test_a_due_probe_is_queued_once_skipped_while_its_range_runs_and_overlaps_are_refused(self):
        body = agentless_discovery.ProbeSchedule(cidr="10.20.0.0/24", every="daily")
        listed = await agentless_discovery.set_probe_schedule(body, db=self.pool, user=ADMIN)
        self.assertEqual([(s["cidr"], s["every"]) for s in listed["schedules"]], [("10.20.0.0/24", "daily")])
        with self.assertRaises(HTTPException) as refused:
            await agentless_discovery.set_probe_schedule(agentless_discovery.ProbeSchedule(cidr="10.20.0.0/23", every="weekly",
                                                                                          weekday=1), db=self.pool, user=ADMIN)
        self.assertEqual(refused.exception.status_code, 409)
        with self.assertRaises(HTTPException) as refused:
            await agentless_discovery.set_probe_schedule(agentless_discovery.ProbeSchedule(cidr="10.30.0.0/24", every="weekly"),
                                                         db=self.pool, user=ADMIN)
        self.assertEqual(refused.exception.status_code, 400)
        async with self.pool.acquire() as conn:
            due = await conn.fetchval("SELECT next_run_at FROM discovery_probe_schedules")
            self.assertEqual(await agentless_discovery.queue_due_probes(conn, due - timedelta(seconds=1)), 0)
            self.assertEqual(await agentless_discovery.queue_due_probes(conn, due), 1)
            self.assertEqual(await agentless_discovery.queue_due_probes(conn, due + timedelta(minutes=1)), 0)  # not twice
            job = await conn.fetchrow("SELECT cidr, status, created_by FROM discovery_probe_jobs")
            self.assertEqual(tuple(job), ("10.20.0.0/24", "queued", "schedule"))
            schedule = await conn.fetchrow("SELECT next_run_at, last_job_id FROM discovery_probe_schedules")
            self.assertEqual(schedule["next_run_at"], due + timedelta(days=1))
            # the next day the run is still going: that occurrence is skipped, never a second run of the range
            self.assertEqual(await agentless_discovery.queue_due_probes(conn, due + timedelta(days=1)), 0)
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM discovery_probe_jobs"), 1)
            skipped = await conn.fetchrow("SELECT next_run_at, last_skipped_at FROM discovery_probe_schedules")
            self.assertEqual((skipped["next_run_at"], skipped["last_skipped_at"]), (due + timedelta(days=2), due + timedelta(days=1)))
            # probing off: nothing is queued
            await conn.execute("UPDATE discovery_probe_jobs SET status = 'completed'")
            await conn.execute("UPDATE discovery_probe_settings SET enabled = false")
            self.assertEqual(await agentless_discovery.queue_due_probes(conn, due + timedelta(days=3)), 0)
        listed = await agentless_discovery.get_probe_schedules(db=self.pool, _user=None)
        self.assertEqual(listed["schedules"][0]["lastJob"]["status"], "completed")
        await agentless_discovery.set_probe_schedule(agentless_discovery.ProbeSchedule(cidr="10.20.0.0/24", every="off"),
                                                     db=self.pool, user=ADMIN)
        self.assertEqual((await agentless_discovery.get_probe_schedules(db=self.pool, _user=None))["schedules"], [])

    async def test_a_new_window_moves_every_next_run(self):
        await agentless_discovery.set_probe_schedule(agentless_discovery.ProbeSchedule(cidr="10.40.0.0/24", every="weekly",
                                                                                      weekday=2), db=self.pool, user=ADMIN)
        await agentless_discovery.set_probe_settings(agentless_discovery.ProbeSettings(enabled=True, window=agentless_discovery.ProbeWindow(
            start="01:30", end="04:00", days=[2], timezone="UTC")), db=self.pool, user=ADMIN)
        async with self.pool.acquire() as conn:
            moved = await conn.fetchval("SELECT next_run_at FROM discovery_probe_schedules")
        self.assertEqual((moved.isoweekday(), moved.hour, moved.minute), (2, 1, 30))
