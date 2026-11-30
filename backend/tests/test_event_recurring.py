"""Recurring events (event_recurring.py): parameters, which rows count a range, the aggregates
created once with their policies, the answer cache, and the route's permission."""

import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock
from uuid import uuid4

from fastapi.testclient import TestClient

import event_recurring as er
from auth import ROLE_PERMISSIONS, CurrentUser, get_current_user
from dependencies import verify_api_key
from main import app

NOW = datetime(2026, 11, 29, 20, 27, 41, tzinfo=timezone.utc)
H, D = timedelta(hours=1), timedelta(days=1)


class ParseQueryTests(unittest.TestCase):
    def test_default_is_24_hours_to_the_end_of_the_minute_all_sources(self):
        q = er.parse_query(now=NOW)
        self.assertEqual(q.until, datetime(2026, 11, 29, 20, 28, tzinfo=timezone.utc))  # events of this minute count
        self.assertEqual(q.until - q.since, timedelta(hours=24))
        self.assertEqual(q.sources, ("eventlog", "security"))
        self.assertEqual((q.sort, q.service_logons, q.limit), ("nodes", False, er.DEFAULT_LIMIT))

    def test_the_same_minute_is_the_same_question(self):
        # the cache key: a reload within the minute gets the kept answer
        self.assertEqual(er.parse_query(range="7d", now=NOW), er.parse_query(range="7d", now=NOW + timedelta(seconds=15)))

    def test_custom_range_and_one_source(self):
        q = er.parse_query(since="2026-11-20T10:00:00Z", until="2026-11-21T10:00:00Z", source="security",
                           sort="events", service_logons=True, limit=900, now=NOW)
        self.assertEqual(q.since, datetime(2026, 11, 20, 10, tzinfo=timezone.utc))
        self.assertEqual(q.sources, ("security",))
        self.assertEqual((q.sort, q.service_logons, q.limit), ("events", True, er.MAX_LIMIT))

    def test_bad_values_are_refused(self):
        for kwargs in ({"range": "2h"}, {"source": "file"}, {"sort": "time"},
                       {"since": "2026-11-21T00:00:00Z", "until": "2026-11-20T00:00:00Z"},
                       {"since": "2026-01-01T00:00:00Z", "until": "2026-11-20T00:00:00Z"},
                       {"since": "yesterday"}):
            with self.assertRaises(ValueError, msg=kwargs):
                er.parse_query(now=NOW, **kwargs)


class PlanTests(unittest.TestCase):
    hourly_end = datetime(2026, 11, 29, 20, tzinfo=timezone.utc)     # 19:00-20:00 counted
    daily_end = datetime(2026, 11, 29, tzinfo=timezone.utc)          # yesterday counted

    def plan(self, since, until=NOW, hourly_end=hourly_end, daily_end=daily_end):
        return er.plan_security(since, until, NOW, hourly_end, daily_end)

    def test_24_hours_from_hourly_rows_and_the_newest_events(self):
        start, pieces = self.plan(NOW - 24 * H)
        self.assertEqual(start, datetime(2026, 11, 28, 20, tzinfo=timezone.utc))
        self.assertEqual([(p.table, p.start, p.end) for p in pieces], [
            (er.HOURLY, start, self.hourly_end), ("raw", self.hourly_end, NOW)])

    def test_7_days_from_midnight_daily_then_hourly_then_events(self):
        start, pieces = self.plan(NOW - 7 * D)
        self.assertEqual(start, datetime(2026, 11, 22, tzinfo=timezone.utc))
        self.assertEqual([p.table for p in pieces], [er.DAILY, er.HOURLY, "raw"])
        self.assertEqual(pieces[0].end, self.daily_end)
        self.assertEqual((pieces[1].start, pieces[1].end), (self.daily_end, self.hourly_end))

    def test_no_counted_rows_yet_reads_the_events(self):
        start, pieces = self.plan(NOW - 24 * H, hourly_end=None, daily_end=None)
        self.assertEqual([(p.table, p.start, p.end) for p in pieces], [("raw", start, NOW)])

    def test_daily_rows_behind_are_taken_from_the_hourly_rows(self):
        start, pieces = self.plan(NOW - 7 * D, daily_end=datetime(2026, 11, 27, tzinfo=timezone.utc))
        self.assertEqual([p.table for p in pieces], [er.DAILY, er.HOURLY, "raw"])
        self.assertEqual(pieces[1].start, datetime(2026, 11, 27, tzinfo=timezone.utc))

    def test_an_old_range_is_whole_days(self):
        start, pieces = self.plan(datetime(2026, 11, 1, 10, tzinfo=timezone.utc), datetime(2026, 11, 5, 15, tzinfo=timezone.utc))
        self.assertEqual(start, datetime(2026, 11, 1, tzinfo=timezone.utc))
        self.assertEqual([(p.table, p.end) for p in pieces], [(er.DAILY, datetime(2026, 11, 6, tzinfo=timezone.utc))])

    def test_pieces_meet_without_gap_or_overlap(self):
        for since in (NOW - H, NOW - 24 * H, NOW - 2 * D - H, NOW - 30 * D):
            start, pieces = self.plan(since)
            self.assertEqual(pieces[0].start, start)
            for a, b in zip(pieces, pieces[1:]):
                self.assertEqual(a.end, b.start)
            self.assertEqual(pieces[-1].end, NOW)


class SqlTests(unittest.TestCase):
    def test_service_logons_left_out_unless_asked(self):
        pieces = [er.Piece(er.HOURLY, NOW - D, NOW - H), er.Piece("raw", NOW - H, NOW)]
        sql, params = er._security_sql(pieces, False, "nodes", 100)
        self.assertIn("NOT service_logon", sql)
        self.assertIn("NOT (coalesce(user_id, '') IN ('SYSTEM'", sql)
        self.assertEqual(params[-1], 100)
        sql, _ = er._security_sql(pieces, True, "events", 100)
        self.assertNotIn("NOT service_logon", sql)
        self.assertNotIn("NOT (coalesce(user_id", sql)
        self.assertIn("ORDER BY events DESC, nodes DESC", sql)

    def test_aggregate_definitions_match_the_list(self):
        hourly = er.VIEWS[er.HOURLY]
        self.assertIn("event_type NOT LIKE 'agent.%'", hourly)
        self.assertIn(er.SECURITY_EVENT_ID_SQL, hourly)
        self.assertIn("timescaledb.materialized_only = true", hourly)
        self.assertIn(f"FROM {er.HOURLY}", er.VIEWS[er.DAILY])  # daily rows built from the hourly ones


class Conn:
    def __init__(self, existing=()):
        self.existing = set(existing)
        self.sql = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def transaction(self):
        return self

    def acquire(self):
        return self

    async def fetch(self, query, *args):
        return [{"view_name": v} for v in self.existing]

    async def execute(self, query, *args):
        self.sql.append((" ".join(query.split()), args))


class EnsureSchemaTests(unittest.IsolatedAsyncioTestCase):
    async def test_creates_both_with_policies_hourly_first(self):
        conn = Conn()
        await er.ensure_schema(conn)
        created = [s for s, _ in conn.sql if s.startswith("CREATE MATERIALIZED VIEW")]
        self.assertEqual([c.split()[3] for c in created], [er.HOURLY, er.DAILY])
        for sql in created:
            self.assertIn("WITH NO DATA", sql)  # never fills at startup
        refresh = [a for s, a in conn.sql if "add_continuous_aggregate_policy" in s]
        self.assertEqual([a[0] for a in refresh], [er.HOURLY, er.DAILY])
        self.assertTrue(all(a[1] == er.REFRESH_LOOKBACK for a in refresh))
        retention = {a[0]: a[1] for s, a in conn.sql if "add_retention_policy" in s}
        self.assertEqual(retention, {er.HOURLY: er.HOURLY_KEEP_DAYS, er.DAILY: er.DAILY_KEEP_DAYS})
        # the daily refresh never counts a day again from hourly rows that are dropped
        self.assertGreater(timedelta(days=er.HOURLY_KEEP_DAYS), er.REFRESH_LOOKBACK)
        self.assertEqual(len([s for s, _ in conn.sql if "next_start => now()" in s]), 2)

    async def test_existing_ones_keep_their_data_and_get_missing_policies(self):
        conn = Conn(existing=er.VIEWS)
        await er.ensure_schema(conn)
        self.assertFalse([s for s, _ in conn.sql if "CREATE MATERIALIZED" in s or "set_chunk_time_interval" in s or "next_start" in s])
        self.assertTrue(all("if_not_exists => true" in s for s, _ in conn.sql if "add_" in s))
        self.assertEqual(len([s for s, _ in conn.sql if "add_" in s]), 4)

    async def test_a_failure_is_logged_not_raised(self):
        conn = Conn()

        async def fail(query, *args):
            raise RuntimeError("no timescaledb")
        conn.execute = fail
        with self.assertLogs("event_recurring", "ERROR"):
            await er.ensure_schema(conn)


class CacheTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        er._cache.clear()
        er._running.clear()

    async def test_one_count_for_requests_at_the_same_time_then_kept(self):
        calls = []

        async def count(pool, q, **kwargs):
            calls.append(q)
            await asyncio.sleep(0.01)
            return {"stopped": False, "groups": []}
        q = er.parse_query(now=NOW)
        with mock.patch.object(er, "recurring", count):
            results = await asyncio.gather(*(er.cached(None, q) for _ in range(5)))
            await er.cached(None, q)
        self.assertEqual(len(calls), 1)
        self.assertTrue(all(r is results[0] for r in results))

    async def test_stopped_answers_are_not_kept(self):
        calls = []

        async def count(pool, q, **kwargs):
            calls.append(q)
            return {"stopped": True, "groups": []}
        q = er.parse_query(now=NOW)
        with mock.patch.object(er, "recurring", count):
            await er.cached(None, q)
            await er.cached(None, q)
        self.assertEqual(len(calls), 2)


    async def test_at_most_max_concurrent_counts_at_once(self):
        running, most = 0, 0

        async def count(pool, q, **kwargs):
            nonlocal running, most
            running += 1
            most = max(most, running)
            await asyncio.sleep(0.01)
            running -= 1
            return {"stopped": False, "groups": []}
        questions = [er.parse_query(range=r, sort=s, now=NOW) for r in er.RANGES for s in er.SORTS]
        with mock.patch.object(er, "recurring", count):
            await asyncio.gather(*(er.cached(None, q) for q in questions))
        self.assertEqual(most, er.MAX_CONCURRENT)


class RouteTests(unittest.TestCase):
    def setUp(self):
        app.dependency_overrides[verify_api_key] = lambda: {"sub": "user"}

    def tearDown(self):
        app.dependency_overrides.clear()

    def _get(self, path):
        client = TestClient(app, raise_server_exceptions=False)  # no "with": startup would connect to the database
        try:
            return client.get(path)
        finally:
            client.close()

    def test_needs_eventlog_read(self):
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(str(uuid4()), "nobody", [])
        self.assertEqual(self._get("/api/v1/events/recurring").status_code, 403)

    def test_bad_parameters_are_400(self):
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(str(uuid4()), "viewer", ROLE_PERMISSIONS["viewer"])
        self.assertEqual(self._get("/api/v1/events/recurring?range=2h").status_code, 400)
        self.assertEqual(self._get("/api/v1/events/recurring?source=file").status_code, 400)


if __name__ == "__main__":
    unittest.main()
