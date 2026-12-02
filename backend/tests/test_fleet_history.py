"""fleet_history.trend: a day without recorded numbers stays None (a gap), alerts are counted for every day."""
import asyncio
import unittest
from datetime import date, timedelta
from unittest import mock

import fleet_history
import node_status

TODAY = date(2026, 12, 1)


class Conn:
    def __init__(self, rows, alerts):
        self.rows, self.alerts = rows, alerts

    async def fetch(self, sql, *args):
        return self.alerts if "FROM alerts" in sql else self.rows


def stats(day, seen):
    return {"day": day, "nodes": 10, "nodes_seen": seen, "critical_cves": 3, "high_cves": 4, "nodes_with_critical": 2}


class TrendTests(unittest.TestCase):
    def run_trend(self, rows, alerts=()):
        with mock.patch.object(fleet_history, "today", return_value=TODAY):
            return asyncio.run(fleet_history.trend(Conn(rows, list(alerts)), 7))

    def test_no_history(self):
        result = self.run_trend([])
        self.assertIsNone(result["since"])
        self.assertEqual(len(result["days"]), 7)
        self.assertTrue(all(d["nodes_seen"] is None and d["critical_cves"] is None for d in result["days"]))
        self.assertTrue(all(d["alerts"] == 0 for d in result["days"]))

    def test_recorded_days_only(self):
        yesterday = TODAY - timedelta(days=1)
        result = self.run_trend([stats(yesterday, 8), stats(TODAY, 0)], [{"day": TODAY - timedelta(days=5), "n": 4}])
        days = {d["date"]: d for d in result["days"]}
        self.assertEqual(result["since"], yesterday.isoformat())
        self.assertEqual(days[yesterday.isoformat()]["nodes_seen"], 8)
        # 0 recorded is a real 0, unlike a day without a row
        self.assertEqual(days[TODAY.isoformat()]["nodes_seen"], 0)
        self.assertIsNone(days[(TODAY - timedelta(days=2)).isoformat()]["nodes_seen"])
        self.assertEqual(days[(TODAY - timedelta(days=5)).isoformat()]["alerts"], 4)
        self.assertEqual([d["date"] for d in result["days"]][0], (TODAY - timedelta(days=6)).isoformat())


class ActiveAlertsTests(unittest.TestCase):
    def test_counts_fired_alerts(self):
        # alerting.py creates alerts as 'fired'; the dashboard counted 'active', which no alert has
        self.assertIn("status = 'fired'", node_status.ACTIVE_ALERTS_SQL)


if __name__ == "__main__":
    unittest.main()
