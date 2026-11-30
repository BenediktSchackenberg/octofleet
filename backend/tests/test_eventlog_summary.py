"""Daily event log counts for the Recurring view (eventlog_summary.py): which days a run counts,
how a range is split into counted days and entries, and the tables."""

import unittest
from datetime import date, datetime, timedelta, timezone

import event_recurring as er
import eventlog_summary as es

TODAY = date(2026, 11, 29)
NOW = datetime(2026, 11, 29, 20, 28, tzinfo=timezone.utc)


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


def days(first, n):
    return [first + timedelta(days=i) for i in range(n)]


class DaysToCountTests(unittest.TestCase):
    def todo(self, **kw):
        args = dict(oldest=date(2026, 11, 25), today=TODAY, counted=set(), changed=set(), full=False, oldest_changed=False)
        args.update(kw)
        return es.days_to_count(**args)

    def test_first_run_counts_every_past_day_not_today(self):
        self.assertEqual(self.todo(), days(date(2026, 11, 25), 4))

    def test_nothing_new_counts_nothing(self):
        self.assertEqual(self.todo(counted=set(days(date(2026, 11, 25), 4)), changed={TODAY}), [])

    def test_yesterday_after_midnight_and_late_entries(self):
        counted = set(days(date(2026, 11, 25), 3))   # up to the 27th
        self.assertEqual(self.todo(counted=counted, changed={date(2026, 11, 26), TODAY, date(2026, 1, 1)}),
                         [date(2026, 11, 26), date(2026, 11, 28)])

    def test_oldest_day_again_after_retention_and_all_days_once_a_day(self):
        counted = set(days(date(2026, 11, 25), 4))
        self.assertEqual(self.todo(counted=counted, oldest_changed=True), [date(2026, 11, 25)])
        self.assertEqual(self.todo(counted=counted, full=True), days(date(2026, 11, 25), 4))


class PlanEventlogTests(unittest.TestCase):
    def test_counted_whole_days_from_the_table_and_the_rest_from_entries(self):
        since = NOW - timedelta(days=7)
        counted = set(days(date(2026, 11, 20), 9)) - {date(2026, 11, 25)}   # the 25th not counted yet
        got_days, raw = er.plan_eventlog(since, NOW, counted)
        self.assertEqual(got_days, [d for d in days(date(2026, 11, 23), 6) if d != date(2026, 11, 25)])
        self.assertEqual(raw, [(since, utc(2026, 11, 23), False), (utc(2026, 11, 25), utc(2026, 11, 26), False),
                               (utc(2026, 11, 29), NOW, True)])

    def test_nothing_counted_or_a_short_range_reads_entries(self):
        self.assertEqual(er.plan_eventlog(NOW - timedelta(days=7), NOW, set()), ([], [(NOW - timedelta(days=7), NOW, True)]))
        self.assertEqual(er.plan_eventlog(NOW - timedelta(hours=24), NOW, set(days(date(2026, 11, 1), 29)))[0], [])

    def test_sql_reads_the_counted_days_by_group_id(self):
        sql, params = er._eventlog_sql(NOW - timedelta(days=7), NOW, "nodes", 100, [date(2026, 11, 24)],
                                       [(NOW - timedelta(days=7), datetime(2026, 11, 24, tzinfo=timezone.utc), False)])
        self.assertIn(f"FROM {es.TABLE} WHERE day = ANY(", sql)
        self.assertIn("-dense_rank()", sql)   # groups not numbered yet
        self.assertIn([date(2026, 11, 24)], params)


class Conn:
    def __init__(self):
        self.sql = []

    async def execute(self, query, *args):
        self.sql.append(" ".join(query.split()))


class SchemaTests(unittest.IsolatedAsyncioTestCase):
    async def test_tables_created_if_missing(self):
        conn = Conn()
        await es.ensure_schema(conn)
        self.assertEqual([s.split()[5] for s in conn.sql], [es.GROUPS, es.TABLE, es.DAYS])
        self.assertTrue(all("IF NOT EXISTS" in s for s in conn.sql))

    def test_recount_is_one_day_by_group_id(self):
        self.assertIn("GROUP BY 2, 3", es.RECOUNT_SQL)
        self.assertIn("interval '1 day'", es.RECOUNT_SQL)
        self.assertIn("collected_at > $1", es.NEW_GROUPS_SQL)


if __name__ == "__main__":
    unittest.main()
