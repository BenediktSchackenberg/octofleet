"""The release mirror's admin setting and its behavior without internet access (agent_mirror.py).

The mirror could only be turned off with AGENT_RELEASE_MIRROR (a restart), checked every hour, and logged a
WARNING on every failed check (every 15 min without internet access). Now:
- the setting `agent_release_mirror` ({"enabled", "interval_hours"}) turns it off or sets the interval;
  AGENT_RELEASE_MIRROR=off stays a hard off that wins over the setting;
- off creates no HTTP client (no request, no DNS lookup);
- a failed check is retried after 15 min, 30 min, 1 h, ... up to the interval;
- one WARNING when checks start failing, DEBUG for the rest of the streak, one INFO when GitHub answers again;
- a changed setting wakes the scheduler.
"""
import asyncio
import logging
import unittest
from contextlib import asynccontextmanager
from datetime import timedelta
from unittest import mock

import agent_mirror
from agent_mirror import Setting
from tests.test_agent_mirror import NOW


class FakeConn:
    """The few statements run_once / check_now / worker run, against a dict."""

    def __init__(self, db: dict):
        self.db = db

    async def fetchval(self, sql, *args):
        if "system_settings" in sql:
            return self.db.get("setting")
        if "pg_try_" in sql:  # the session lock
            return True
        return None

    async def fetchrow(self, sql, *args):
        return self.db.get("row")

    async def execute(self, sql, *args):
        self.db.setdefault("executed", []).append(sql)


class FakePool:
    def __init__(self, db: dict):
        self.db = db

    @asynccontextmanager
    async def _acquire(self):
        yield FakeConn(self.db)

    def acquire(self):
        return self._acquire()


class SettingTests(unittest.TestCase):
    def test_defaults_on_and_hourly(self):
        self.assertEqual(Setting().as_dict(), {"enabled": True, "interval_hours": 1})
        self.assertEqual(agent_mirror.resolve(Setting(), env_enabled=True),
                         {"active": True, "env_off": False, "enabled": True, "interval_hours": 1})

    def test_environment_off_wins_over_the_setting(self):
        resolved = agent_mirror.resolve(Setting(True, 6), env_enabled=False)
        self.assertEqual((resolved["active"], resolved["env_off"], resolved["enabled"]), (False, True, True))

    def test_setting_off(self):
        resolved = agent_mirror.resolve(Setting(False, 24), env_enabled=True)
        self.assertEqual((resolved["active"], resolved["env_off"], resolved["interval_hours"]), (False, False, 24))

    def test_parse_valid_and_partial(self):
        self.assertEqual(agent_mirror.parse_setting({"enabled": False, "interval_hours": 168}), Setting(False, 168))
        self.assertEqual(agent_mirror.parse_setting('{"interval_hours": 6}'), Setting(True, 6))
        self.assertEqual(agent_mirror.parse_setting({}), Setting())

    def test_parse_rejects_bad_values(self):
        for bad in ({"interval_hours": 2}, {"interval_hours": "1"}, {"interval_hours": True}, {"enabled": "no"},
                    {"enabled": True, "other": 1}, "not json", ["enabled"], {"interval_hours": 0}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                agent_mirror.parse_setting(bad)

    def test_broken_stored_setting_means_defaults(self):
        db = {"setting": '{"interval_hours": 5}'}
        with self.assertLogs("agent_mirror", "WARNING"):
            setting = asyncio.run(agent_mirror.load_setting(FakeConn(db)))
        self.assertEqual(setting, Setting())
        self.assertEqual(asyncio.run(agent_mirror.load_setting(FakeConn({}))), Setting())


class BackoffTests(unittest.TestCase):
    def test_doubles_from_15_minutes_up_to_the_interval(self):
        minutes = [agent_mirror.backoff_seconds(n, 24) / 60 for n in range(1, 10)]
        self.assertEqual(minutes, [15, 30, 60, 120, 240, 480, 960, 1440, 1440])

    def test_capped_by_a_short_interval(self):
        self.assertEqual([agent_mirror.backoff_seconds(n, 1) / 60 for n in range(1, 6)], [15, 30, 60, 60, 60])
        self.assertEqual(agent_mirror.backoff_seconds(10_000, 168), 168 * 3600)

    def test_no_failure_is_the_interval(self):
        self.assertEqual(agent_mirror.backoff_seconds(0, 6), 6 * 3600)

    def test_next_due(self):
        row = lambda **kw: {"checked_at": NOW, "retry_after": None, "failed_checks": 0, **kw}  # noqa: E731
        self.assertEqual(agent_mirror.next_due(row(), Setting(True, 6), NOW), NOW + timedelta(hours=6))
        self.assertEqual(agent_mirror.next_due(row(failed_checks=2), Setting(True, 6), NOW), NOW + timedelta(minutes=30))
        self.assertEqual(agent_mirror.next_due(row(checked_at=None), Setting(), NOW), NOW)
        later = NOW + timedelta(hours=3)
        self.assertEqual(agent_mirror.next_due(row(retry_after=later), Setting(), NOW), later)


class StreakLogTests(unittest.TestCase):
    def test_one_warning_per_failing_streak_and_one_info_on_recovery(self):
        state = {"failed_checks": 0, "failing_since": None}
        with self.assertLogs("agent_mirror", logging.DEBUG) as logs:
            for n in range(6):
                now = NOW + timedelta(minutes=15 * n)
                since, failed = agent_mirror._streak(state, Setting(), now, "ConnectError: [Errno -3] name resolution")
                state = {"failed_checks": failed, "failing_since": since}
            self.assertEqual((state["failing_since"], state["failed_checks"]), (NOW, 6))
            since, failed = agent_mirror._streak(state, Setting(), NOW + timedelta(hours=2), None)
        self.assertEqual((since, failed), (None, 0))
        levels = [record.levelname for record in logs.records]
        self.assertEqual(levels, ["WARNING"] + ["DEBUG"] * 5 + ["INFO"])
        self.assertIn("GitHub not reachable: ConnectError", logs.records[0].getMessage())
        self.assertIn("retrying, next at 2026-12-09 12:15 UTC", logs.records[0].getMessage())
        self.assertIn("GitHub reachable again (6 failed checks since 2026-12-09 12:00 UTC)", logs.records[-1].getMessage())

    def test_success_without_a_streak_logs_nothing(self):
        with self.assertNoLogs("agent_mirror", logging.DEBUG):
            self.assertEqual(agent_mirror._streak({"failed_checks": 0, "failing_since": None}, Setting(), NOW, None),
                             (None, 0))


class OffTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(agent_mirror, "ENABLED", True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_setting_off_creates_no_client(self):
        db = {"setting": '{"enabled": false, "interval_hours": 1}', "row": {}}
        factory = mock.MagicMock()
        result = asyncio.run(agent_mirror.run_once(FakePool(db), client_factory=factory))
        self.assertEqual((result["ran"], result["reason"]), (False, "disabled"))
        factory.assert_not_called()
        self.assertNotIn("executed", db)  # no lock, no status write

    def test_environment_off_creates_no_client_and_reads_nothing(self):
        factory, pool = mock.MagicMock(), mock.MagicMock()
        with mock.patch.object(agent_mirror, "ENABLED", False):
            result = asyncio.run(agent_mirror.run_once(pool, client_factory=factory))
        self.assertEqual(result["reason"], "off")
        factory.assert_not_called()
        pool.acquire.assert_not_called()

    def test_check_now_with_the_setting_off(self):
        db = {"setting": '{"enabled": false, "interval_hours": 1}', "row": {"running_since": None, "retry_after": None}}
        self.assertEqual(asyncio.run(agent_mirror.check_now(FakePool(db))), {"started": False, "reason": "disabled"})


class WorkerTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(agent_mirror, "ENABLED", True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_setting_off_no_check_until_turned_on_then_at_once(self):
        db = {"setting": '{"enabled": false, "interval_hours": 1}',
              "row": {"checked_at": NOW, "retry_after": None, "failed_checks": 0}}
        calls = []

        async def run_check(pool):
            calls.append(db["setting"])
            db["row"] = {**db["row"], "checked_at": agent_mirror.datetime.now(agent_mirror.timezone.utc)}
            return {"ran": True, "ok": True}

        async def go():
            task = asyncio.create_task(agent_mirror.worker(FakePool(db), start_delay=0, run_check=run_check))
            await asyncio.sleep(0.3)
            self.assertEqual(calls, [])  # off: the worker waits (up to POLL_SECONDS) without checking
            db["setting"] = '{"enabled": true, "interval_hours": 1}'
            agent_mirror.wake()
            for _ in range(50):
                if calls:
                    break
                await asyncio.sleep(0.02)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        asyncio.run(go())
        self.assertEqual(len(calls), 1)  # the startup check is owed: it runs as soon as the mirror is on

    def test_interval_change_is_picked_up_at_once(self):
        # last check 2 h ago with a weekly interval: nothing is due; with 1 h it is due at once
        recent = agent_mirror.datetime.now(agent_mirror.timezone.utc) - timedelta(hours=2)
        db = {"setting": '{"enabled": true, "interval_hours": 168}',
              "row": {"checked_at": recent, "retry_after": None, "failed_checks": 0}}
        calls = []

        async def run_check(pool):
            calls.append(db["setting"])
            db["row"] = {**db["row"], "checked_at": agent_mirror.datetime.now(agent_mirror.timezone.utc)}
            return {"ran": True, "ok": True}

        async def go():
            task = asyncio.create_task(agent_mirror.worker(FakePool(db), start_delay=0, run_check=run_check))
            await asyncio.sleep(0.3)
            self.assertEqual(len(calls), 1)  # the startup check
            db["setting"] = '{"enabled": true, "interval_hours": 1}'
            db["row"] = {**db["row"], "checked_at": recent}
            agent_mirror.wake()
            for _ in range(50):
                if len(calls) > 1:
                    break
                await asyncio.sleep(0.02)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        asyncio.run(go())
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
