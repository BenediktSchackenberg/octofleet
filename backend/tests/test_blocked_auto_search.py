"""The agent's automatic update search blocked by "Turn off access to all Windows Update features" without WSUS:
recognised as such (no search job of the node waits for an answer) and kept apart from the last search that ran."""
import unittest

from routers import patches

BLOCKED = {"status": "failed", "error": "Blocked by policy", "source": "windows_update",
           "policy": {"drivers_excluded": False, "drivers_excluded_by": [], "online_blocked": True, "blocked": True}}
NODE = "11111111-1111-1111-1111-111111111111"


class _Conn:
    def __init__(self, open_job):
        self.open_job, self.calls = open_job, []

    async def fetchval(self, sql, *args):
        self.calls.append((sql, args))
        return self.open_job


class AutomaticBlockedTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_blocked_search_without_a_search_job_is_automatic(self):
        conn = _Conn(open_job=False)
        self.assertTrue(await patches.is_automatic_blocked(conn, NODE, BLOCKED))
        self.assertEqual(len(conn.calls), 1)
        self.assertIn("run_kind = 'patch_scan'", conn.calls[0][0])
        self.assertEqual(conn.calls[0][1], (NODE,))

    async def test_a_search_job_waiting_for_its_answer_fails_as_asked(self):
        self.assertFalse(await patches.is_automatic_blocked(_Conn(open_job=True), NODE, BLOCKED))

    async def test_other_failures_and_results_are_not_asked_about(self):
        conn = _Conn(open_job=False)
        for scan in ({**BLOCKED, "policy": {**BLOCKED["policy"], "blocked": False}},  # failed for another reason
                     {**BLOCKED, "status": "succeeded"}, {**BLOCKED, "policy": None},
                     {"status": "failed", "error": "0x8024402c"}):
            self.assertFalse(await patches.is_automatic_blocked(conn, NODE, scan))
        self.assertEqual(conn.calls, [], "no query for a search that was not blocked")

    def test_a_blocked_search_keeps_a_search_that_ran(self):
        """record_blocked's statement: a succeeded or partial search keeps its time, status, source and policy"""
        import inspect
        source = inspect.getsource(patches.record_blocked)
        for column in ("scanned_at", "source", "server", "error", "policy", "status"):
            self.assertIn(f"{column} = CASE WHEN node_patch_scans.status IN ('succeeded', 'partial') THEN node_patch_scans.{column}",
                          source)


if __name__ == "__main__":
    unittest.main()
