"""Retention settings become TimescaleDB policies (retention.py): existing jobs, also ones
made by hand, are adopted or replaced, never duplicated."""

import unittest
from unittest.mock import AsyncMock

import retention

EVENTS = retention.TARGETS["security_events"]
HARDWARE = retention.TARGETS["hardware_changes"]


class FakeConn:
    """Answers the catalog reads of retention.py and records every policy change."""

    def __init__(self, hypertable=True, compression_enabled=False, chunk_days=7, jobs=None):
        self.hypertable = hypertable
        self.compression_enabled = compression_enabled
        self.chunk_days = chunk_days
        self.jobs = dict(jobs or {})  # proc -> days
        self.calls = []

    async def fetchrow(self, query, *args):
        if "timescaledb_information.hypertables" in query:
            if not self.hypertable:
                return None
            return {"compression_enabled": self.compression_enabled, "chunk_seconds": self.chunk_days * 86400}
        if "timescaledb_information.jobs" in query:
            _table, proc, _key, days = args
            if proc not in self.jobs:
                return None
            return {"job_id": 1000, "current": f"{self.jobs[proc]} days", "same": self.jobs[proc] == days}
        raise AssertionError(query)

    async def execute(self, query, *args):
        self.calls.append((" ".join(query.split()), args))
        if "remove_retention_policy" in query:
            self.jobs.pop("policy_retention", None)
        if "add_retention_policy" in query:
            assert "policy_retention" not in self.jobs, "second retention policy"
            self.jobs["policy_retention"] = args[1]
        if "remove_compression_policy" in query:
            self.jobs.pop("policy_compression", None)
        if "add_compression_policy" in query:
            assert "policy_compression" not in self.jobs, "second compression policy"
            self.jobs["policy_compression"] = args[1]
        if "timescaledb.compress," in query:
            self.compression_enabled = True

    def called(self, name):
        return [c for c in self.calls if name in c[0]]


class ApplyTests(unittest.IsolatedAsyncioTestCase):
    async def test_unmanaged_upgrade_never_changes_existing_jobs(self):
        conn = FakeConn(jobs={"policy_retention": 365})
        conn.fetch = AsyncMock(return_value=[{
            "category": "security_events", "keep_days": 30,
            "compress_after_days": 7, "legal_hold": False, "management_enabled": False,
        }])
        result = await retention.apply_retention(conn)
        self.assertFalse(result[0]["applied"])
        self.assertEqual(conn.jobs, {"policy_retention": 365})
        self.assertEqual(len(conn.calls), 1)  # advisory lock only

    async def test_new_install_gets_retention_compression_and_daily_chunks(self):
        conn = FakeConn()
        result = await retention.apply_target(conn, EVENTS, 30, 7, False)
        self.assertTrue(result["applied"])
        self.assertEqual(conn.jobs, {"policy_retention": 30, "policy_compression": 7})
        self.assertTrue(conn.compression_enabled)
        self.assertEqual(len(conn.called("set_chunk_time_interval")), 1)
        self.assertIn("compress_segmentby = 'node_id, event_type'", conn.called("timescaledb.compress,")[0][0])

    async def test_existing_hand_made_policy_is_replaced_not_duplicated(self):
        conn = FakeConn(chunk_days=1, compression_enabled=True, jobs={"policy_retention": 14})
        result = await retention.apply_target(conn, EVENTS, 30, 7, False)
        self.assertEqual(conn.jobs["policy_retention"], 30)
        self.assertEqual(len(conn.called("remove_retention_policy")), 1)
        self.assertIn("retention 30 d (was 14 days)", result["changes"])
        self.assertEqual(conn.called("timescaledb.compress,"), [])  # already enabled

    async def test_matching_policies_are_left_alone(self):
        conn = FakeConn(chunk_days=1, compression_enabled=True,
                        jobs={"policy_retention": 30, "policy_compression": 7})
        result = await retention.apply_target(conn, EVENTS, 30, 7, False)
        self.assertEqual(result["changes"], [])
        self.assertEqual(conn.calls, [])

    async def test_changed_keep_days_replaces_the_job(self):
        conn = FakeConn(chunk_days=1, compression_enabled=True,
                        jobs={"policy_retention": 30, "policy_compression": 7})
        await retention.apply_target(conn, EVENTS, 60, 14, False)
        self.assertEqual(conn.jobs, {"policy_retention": 60, "policy_compression": 14})

    async def test_legal_hold_removes_retention_and_keeps_compression(self):
        conn = FakeConn(chunk_days=1, compression_enabled=True,
                        jobs={"policy_retention": 30, "policy_compression": 7})
        result = await retention.apply_target(conn, EVENTS, 30, 7, True)
        self.assertEqual(conn.jobs, {"policy_compression": 7})
        self.assertIn("retention removed (legal hold)", result["changes"])
        await retention.apply_target(conn, EVENTS, 30, 7, False)  # hold lifted
        self.assertEqual(conn.jobs["policy_retention"], 30)

    async def test_compression_off_removes_only_the_policy(self):
        conn = FakeConn(chunk_days=1, compression_enabled=True,
                        jobs={"policy_retention": 30, "policy_compression": 7})
        await retention.apply_target(conn, EVENTS, 30, None, False)
        self.assertEqual(conn.jobs, {"policy_retention": 30})

    async def test_hardware_changes_keep_weekly_chunks_without_compression(self):
        conn = FakeConn(chunk_days=7)
        await retention.apply_target(conn, HARDWARE, 365, None, False)
        self.assertEqual(conn.jobs, {"policy_retention": 365})
        self.assertEqual(conn.called("set_chunk_time_interval"), [])
        self.assertFalse(conn.compression_enabled)

    async def test_plain_table_is_reported_not_deleted_row_by_row(self):
        conn = FakeConn(hypertable=False)
        result = await retention.apply_target(conn, EVENTS, 30, 7, False)
        self.assertFalse(result["applied"])
        self.assertEqual(conn.calls, [])


class ValidateTests(unittest.TestCase):
    def test_valid(self):
        self.assertIsNone(retention.validate(30, 7))
        self.assertIsNone(retention.validate(30, None))

    def test_invalid(self):
        for keep, compress in [(0, None), (3651, None), ("30", None), (True, None), (30.5, None),
                               (30, 0), (30, 30), (30, 31), (30, "7")]:
            with self.subTest(keep=keep, compress=compress):
                self.assertIsNotNone(retention.validate(keep, compress))

    def test_defaults(self):
        self.assertEqual(retention.TARGETS["security_events"].keep_days, 30)
        self.assertEqual(retention.TARGETS["security_events"].table, "events_normalized")
        for target in retention.TARGETS.values():
            self.assertIsNone(retention.validate(target.keep_days, target.compress_after_days))


if __name__ == "__main__":
    unittest.main()



class FakePool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        pool = self

        class _Ctx:
            async def __aenter__(self):
                return pool.conn

            async def __aexit__(self, *exc):
                return False
        return _Ctx()


class PurgeConn:
    """The plain-table purge: its config row, the time index, the lock and the DELETE batches"""

    def __init__(self, managed=True, hold=False, indexed=True, locked=False, batches=(10_000, 3)):
        self.managed, self.hold, self.indexed, self.locked = managed, hold, indexed, locked
        self.batches = list(batches)
        self.deletes, self.updates, self.unlocked = [], [], False

    async def fetchval(self, query, *args):
        if "pg_try_advisory_lock" in query:
            return not self.locked
        if "pg_indexes" in query:
            return self.indexed
        raise AssertionError(query)

    async def fetchrow(self, query, *args):
        if "FROM retention_config" in query:
            return {"keep_days": 90, "management_enabled": self.managed, "legal_hold": self.hold}
        raise AssertionError(query)

    async def execute(self, query, *args):
        if query.lstrip().startswith("DELETE"):
            self.deletes.append(args)
            return f"DELETE {self.batches.pop(0)}"
        if "last_purge_at" in query:
            self.updates.append(args)
        if "pg_advisory_unlock" in query:
            self.unlocked = True
        return "OK"


EVENT_LOG = retention.TARGETS["windows_event_log"]


class PurgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_batches_until_less_than_a_batch_with_a_pause_between(self):
        conn = PurgeConn(batches=(10_000, 10_000, 7))
        sleep = AsyncMock()
        deleted = await retention.purge_rows(FakePool(conn), EVENT_LOG, sleep=sleep)
        self.assertEqual(deleted, 20_007)
        self.assertEqual([a for a in conn.deletes], [(90, 10_000)] * 3)
        self.assertEqual(sleep.await_count, 2)          # between batches, not after the last
        self.assertEqual(conn.updates, [("windows_event_log", 20_007)])
        self.assertTrue(conn.unlocked)

    async def test_nothing_without_activation_with_legal_hold_or_without_the_index(self):
        for conn in (PurgeConn(managed=False), PurgeConn(hold=True), PurgeConn(indexed=False)):
            self.assertIsNone(await retention.purge_rows(FakePool(conn), EVENT_LOG, sleep=AsyncMock()))
            self.assertEqual(conn.deletes, [])
            self.assertEqual(conn.updates, [])
            self.assertTrue(conn.unlocked)

    async def test_one_purge_at_a_time(self):
        conn = PurgeConn(locked=True)
        self.assertIsNone(await retention.purge_rows(FakePool(conn), EVENT_LOG, sleep=AsyncMock()))
        self.assertEqual(conn.deletes, [])
        self.assertFalse(conn.unlocked)                  # not ours to release

    async def test_a_plain_table_gets_no_timescaledb_jobs(self):
        conn = FakeConn(hypertable=False)
        result = await retention.apply_target(conn, EVENT_LOG, 90, None, False)
        self.assertEqual(result, {"category": "windows_event_log", "applied": True, "changes": []})
        self.assertEqual(conn.calls, [])

    def test_a_plain_table_has_no_compression(self):
        self.assertIsNone(retention.validate_for(EVENT_LOG, 90, None))
        self.assertIsNotNone(retention.validate_for(EVENT_LOG, 90, 7))
        self.assertIsNone(retention.validate_for(EVENTS, 30, 7))


class SchemaConn:
    """ensure_schema: whether this is a new installation is one query, answered here"""

    def __init__(self, fresh):
        self.fresh = fresh
        self.inserts = []

    async def fetchval(self, query, *args):
        assert "to_regclass('public.retention_config')" in query and "NOT EXISTS (SELECT 1 FROM public.retention_config)" in query, query
        return self.fresh

    async def execute(self, query, *args):
        if "INSERT INTO retention_config" in query:
            self.inserts.append(args)

    def transaction(self):
        class _Tx:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False
        return _Tx()


class EnsureSchemaTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_installation_manages_every_data_type(self):
        conn = SchemaConn(fresh=True)
        await retention.ensure_schema(FakePool(conn))
        self.assertTrue(all(args[3] is True for args in conn.inserts))
        self.assertIn("windows_event_log", [args[0] for args in conn.inserts])

    async def test_existing_installation_waits_for_activation_of_a_new_data_type(self):
        # the row is inserted only if missing (ON CONFLICT keeps an existing one): a data type new in
        # this release starts unmanaged on an existing installation - an upgrade never deletes by itself
        conn = SchemaConn(fresh=False)
        await retention.ensure_schema(FakePool(conn))
        self.assertTrue(all(args[3] is False for args in conn.inserts))
