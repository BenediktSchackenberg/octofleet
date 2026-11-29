"""Windows event log entries stored once (eventlog_store.py): the insert parameters, the check and the
one-time removal of the copies older agents caused."""

import json
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import eventlog_store as es

NOW = datetime(2026, 11, 29, 14, 0, tzinfo=timezone.utc)


def parse(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


class EventRowTests(unittest.TestCase):
    def test_row_with_record_number(self):
        events = es.parse_events([{"logName": "System", "recordId": 41234, "eventId": 1074, "level": 3,
                                   "levelName": "Information", "source": "User32", "message": "restart",
                                   "timestamp": "2026-11-29T13:59:00Z"}, "junk"], parse, NOW)
        self.assertEqual(len(events), 1)
        row = es.event_row("SRV-1", events[0], lambda v: v)
        self.assertEqual(row[:7], ("SRV-1", "System", 1074, 3, "Information", "User32", "restart"))
        self.assertEqual(row[7], datetime(2026, 11, 29, 13, 59, tzinfo=timezone.utc))
        self.assertEqual((row[8], row[9]), (None, 41234))

    def test_row_of_an_older_agent(self):
        event = es.parse_events([{"logName": "Application", "eventId": 1000, "message": "x" * 5000}], parse, NOW)[0]
        row = es.event_row("SRV-1", event, lambda v: v)
        self.assertEqual(row[7], NOW)            # no time: now
        self.assertIsNone(row[9])                # no record number: the content check
        self.assertEqual(len(row[6]), 4000)      # message cut as before
        self.assertIsNone(es.event_row("SRV-1", {**event, "recordId": "abc"}, lambda v: v)[9])


class InsertTests(unittest.IsolatedAsyncioTestCase):
    async def test_counts_what_was_stored_and_skips_a_bad_entry(self):
        conn = AsyncMock()
        conn.execute.side_effect = ["INSERT 0 1", "INSERT 0 0", ValueError("invalid input"), "INSERT 0 1"]
        rows = [("N", "System", 1, 1, "Error", "s", "m", NOW, None, i) for i in range(4)]
        self.assertEqual(await es.insert_events(conn, rows), 2)
        sql = conn.execute.call_args_list[0].args[0]
        self.assertIn("WHERE NOT EXISTS", sql)
        self.assertIn("e.record_id = $10::bigint", sql)
        self.assertIn("e.message IS NOT DISTINCT FROM $7::text", sql)


class FakePool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        conn = self.conn

        class Ctx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False
        return Ctx()


class CleanupTests(unittest.IsolatedAsyncioTestCase):
    async def test_removes_per_node_once_and_remembers_it(self):
        conn = AsyncMock()
        conn.fetchval.return_value = None
        conn.fetch.return_value = [{"node_id": "A"}, {"node_id": "B"}]
        conn.execute.side_effect = ["DELETE 3", "DELETE 0", "INSERT 0 1"]
        es.CLEANUP_PAUSE_SECONDS = 0
        await es.remove_duplicates_once(FakePool(conn))
        deletes = [c for c in conn.execute.call_args_list if "DELETE FROM eventlog_entries" in c.args[0]]
        self.assertEqual([c.args[1] for c in deletes], ["A", "B"])
        self.assertIn("k.id < d.id", deletes[0].args[0])  # the oldest row stays
        marker = conn.execute.call_args_list[-1].args
        self.assertEqual(marker[1], es.DUPLICATE_CLEANUP)
        self.assertEqual(json.loads(marker[2]), {"nodes": 2, "removed": 3})

    async def test_does_nothing_when_it_ran(self):
        conn = AsyncMock()
        conn.fetchval.return_value = 1
        await es.remove_duplicates_once(FakePool(conn))
        conn.fetch.assert_not_called()
        conn.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
