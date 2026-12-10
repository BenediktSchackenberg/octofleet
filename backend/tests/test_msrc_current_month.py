"""The current MSRC month: on Patch Tuesday (the second Tuesday, 17:00 UTC) Microsoft adds the month's document
hours after the release, so the sync reads the list every hour in the 3 days after it until that document is
stored (otherwise every 6 h, never sleeping past the Patch Tuesday), and "up to date" is said only when the
newest stored month is the current Patch Tuesday month - else "<month> data - <current> not loaded yet"."""
import unittest
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock

import msrc


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


class PatchTuesdayTests(unittest.TestCase):
    def test_second_tuesday_17_utc(self):
        self.assertEqual(msrc.patch_tuesday(2026, 12), utc(2026, 12, 8, 17))
        self.assertEqual(msrc.patch_tuesday(2026, 11), utc(2026, 11, 10, 17))
        self.assertEqual(msrc.patch_tuesday(2026, 9), utc(2026, 9, 8, 17))  # the 1st is a Tuesday: the 8th
        self.assertEqual(msrc.patch_tuesday(2027, 6), utc(2027, 6, 8, 17))  # the 1st is a Tuesday
        self.assertEqual(msrc.patch_tuesday(2027, 2), utc(2027, 2, 9, 17))  # the 1st is a Monday

    def test_current_month(self):
        self.assertEqual(msrc.current_patch_month(utc(2026, 12, 8, 16, 59)), date(2026, 11, 1))
        self.assertEqual(msrc.current_patch_month(utc(2026, 12, 8, 17)), date(2026, 12, 1))
        self.assertEqual(msrc.current_patch_month(utc(2026, 12, 31)), date(2026, 12, 1))
        self.assertEqual(msrc.current_patch_month(utc(2027, 1, 5)), date(2026, 12, 1))  # before January's


class NextCheckTests(unittest.TestCase):
    NOV, DEC = date(2026, 11, 1), date(2026, 12, 1)

    def test_hourly_after_patch_tuesday_until_stored(self):
        # 2026-12-09 07:16 UTC: the list did not hold 2026-Dec yet
        self.assertEqual(msrc.next_check_seconds(utc(2026, 12, 9, 7, 16), self.NOV), 3600)
        self.assertEqual(msrc.next_check_seconds(utc(2026, 12, 8, 17), self.NOV), 3600)
        self.assertEqual(msrc.next_check_seconds(utc(2026, 12, 11, 16, 59), self.NOV), 3600)
        self.assertEqual(msrc.next_check_seconds(utc(2026, 12, 9, 7, 16), None), 3600)  # nothing stored yet

    def test_hourly_once_stored_or_after_three_days(self):
        self.assertEqual(msrc.next_check_seconds(utc(2026, 12, 9, 8), self.DEC), 3600)
        self.assertEqual(msrc.next_check_seconds(utc(2026, 12, 11, 17), self.NOV), 3600)
        self.assertEqual(msrc.next_check_seconds(utc(2026, 12, 20), self.NOV), 3600)

    def test_the_admins_interval(self):
        self.assertEqual(msrc.next_check_seconds(utc(2026, 12, 20), self.NOV, 6 * 3600), 6 * 3600)
        # after a Patch Tuesday it still reads hourly until the month's document is stored
        self.assertEqual(msrc.next_check_seconds(utc(2026, 12, 9, 7, 16), self.NOV, 24 * 3600), 3600)
        # and never sleeps past the next Patch Tuesday
        self.assertEqual(msrc.next_check_seconds(utc(2026, 12, 8, 15), self.NOV, 6 * 3600), 2 * 3600)

    def test_never_sleeps_past_patch_tuesday(self):
        self.assertEqual(msrc.next_check_seconds(utc(2026, 12, 8, 16, 30), self.NOV), 1800)
        self.assertEqual(msrc.next_check_seconds(utc(2026, 12, 3), self.NOV), 3600)
        self.assertEqual(msrc.next_check_seconds(utc(2026, 12, 8, 16, 59, 50), self.NOV), msrc.START_DELAY_SECONDS)


def row(revision, latest_revision=7462, latest_month=date(2026, 11, 1)):
    return {"revision": revision, "latest_revision": latest_revision, "build": 26200, "product": "Windows 11 Version 25H2",
            "latest_kb": "5134001", "latest_month": latest_month, "node_month": latest_month,
            "latest_released": utc(2026, 11, 10, 18), "oldest_month": date(2024, 12, 1), "node_id": "n1"}


class StatusTests(unittest.IsolatedAsyncioTestCase):
    async def state(self, stored, now, revision=7462):
        conn = AsyncMock()
        conn.fetch.return_value = [row(revision)]
        conn.fetchval.return_value = stored
        return (await msrc.behind_microsoft(conn, ["n1"], now=now))["n1"]

    async def test_up_to_date_only_with_the_current_month(self):
        state = await self.state(date(2026, 12, 1), utc(2026, 12, 9, 12))
        self.assertEqual((state["up_to_date"], state["current_loaded"], state["current_month"]), (True, True, "2026-12"))

    async def test_current_month_not_loaded_yet(self):
        # the user's case: November stored, December's Patch Tuesday passed - not "up to date (Nov 2026)"
        state = await self.state(date(2026, 11, 1), utc(2026, 12, 9, 7, 16))
        self.assertEqual((state["up_to_date"], state["current_loaded"], state["data_month"], state["current_month"]),
                         (True, False, "2026-11", "2026-12"))

    async def test_before_patch_tuesday_last_month_is_current(self):
        state = await self.state(date(2026, 11, 1), utc(2026, 12, 8, 16))
        self.assertEqual((state["current_loaded"], state["current_month"]), (True, "2026-11"))

    async def test_behind_stays_behind(self):
        state = await self.state(date(2026, 11, 1), utc(2026, 12, 9), revision=7000)
        self.assertEqual((state["up_to_date"], state["current_loaded"]), (False, False))

    def test_unknown_months_count_as_loaded(self):
        self.assertTrue(msrc.behind_state(row(7462))["current_loaded"])


if __name__ == "__main__":
    unittest.main()
