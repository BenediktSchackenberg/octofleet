"""Updates beyond WSUS: the comparison search's report is checked (validate) and only what WSUS did not offer
is kept (not_offered); "behind Microsoft" counts the months between the node's build and Microsoft's newest
update of its release (behind_state) and reads any number of nodes in one statement."""
import unittest
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock

import msrc
import update_comparison

CU_DEC = {"kb_id": "KB5135566", "title": "2026-12 Cumulative Update for Windows 11 Version 25H2 (KB5135566)",
          "category": "security", "severity": "Critical", "update_id": "aaaa1111-0000-4000-8000-000000000001",
          "release_date": "2026-12-08"}
NET = {"kb_id": "KB5135001", "title": ".NET Framework 4.8.1 update (KB5135001)", "category": "security",
       "update_id": "aaaa1111-0000-4000-8000-000000000002"}
DRIVER = {"kb_id": "UPDATE-bbbb2222", "title": "Intel - Display - 32.0.101.7092", "category": "driver",
          "update_id": "bbbb2222-0000-4000-8000-000000000001", "driver": {"class": "Display", "model": "Intel Graphics"}}


class ValidateTests(unittest.TestCase):
    def test_absent_is_none(self):
        self.assertIsNone(update_comparison.validate({"patches": []}))
        self.assertIsNone(update_comparison.validate({"comparison": None}))

    def test_not_a_comparison_is_invalid(self):
        for bad in ("x", [], {"status": "done"}, {"status": "succeeded", "updates": "KB1"}):
            self.assertEqual(update_comparison.validate({"comparison": bad}), "invalid", bad)

    def test_entries_are_checked_and_cut(self):
        c = update_comparison.validate({"comparison": {"status": "succeeded", "updates": [
            CU_DEC, DRIVER, {"kb_id": "KB1", "title": "too short a KB"}, {"title": "no key"}, "x",
            {"kb_id": "KB5135002", "title": "T" * 900, "release_date": "08.12.2026", "severity": "bad"}]}})
        self.assertEqual([u["kb_id"] for u in c["updates"]], ["KB5135566", "UPDATE-bbbb2222", "KB5135002"])
        cu, driver, long = c["updates"]
        self.assertEqual((cu["severity"], cu["release_date"]), ("critical", date(2026, 12, 8)))
        self.assertEqual((driver["driver_class"], driver["severity"]), ("Display", None))
        self.assertEqual((len(long["title"]), long["release_date"], long["severity"]), (500, None, None))

    def test_failed_keeps_reason_not_updates(self):
        c = update_comparison.validate({"comparison": {"status": "failed", "reason": "no_connection",
                                                       "error": "0x8024402C: not resolved", "updates": [CU_DEC]}})
        self.assertEqual((c["reason"], c["error"], c["updates"], c["found"]), ("no_connection", "0x8024402C: not resolved", [], 0))
        self.assertEqual(update_comparison.validate({"comparison": {"status": "failed", "reason": "made up"}})["reason"], "error")

    def test_q4_server_error_and_tls_are_kept(self):
        # Q4 (crun round 10): an HTTP status from Microsoft Update and a failed secure channel are reasons of their own
        for reason, error in (("server_error", "0x80244022: Same as HTTP status 503"), ("tls", "0x80072F8F: secure failure")):
            c = update_comparison.validate({"comparison": {"status": "failed", "reason": reason, "error": error}})
            self.assertEqual((c["reason"], c["error"]), (reason, error))

    def test_one_search_at_a_time_reasons_kept(self):
        # the agent starts one Microsoft Update search at a time: a refused comparison keeps its reason
        for reason in ("previous_still_running", "install_running"):
            c = update_comparison.validate({"comparison": {"status": "failed", "reason": reason, "error": "try again later"}})
            self.assertEqual((c["status"], c["reason"], c["error"]), ("failed", reason, "try again later"))


class NotOfferedTests(unittest.TestCase):
    def rows(self, *entries):
        return update_comparison.validate({"comparison": {"status": "succeeded", "updates": list(entries)}})["updates"]

    def test_by_update_id_then_kb(self):
        offered = [{"kb_id": "KB5135001", "update_id": None},  # WSUS offers .NET by KB (an older agent: no ID)
                   {"kb_id": "UPDATE-bbbb2222", "update_id": "BBBB2222-0000-4000-8000-000000000001"}]
        missing = update_comparison.not_offered(self.rows(CU_DEC, NET, DRIVER), offered)
        self.assertEqual([m["kb_id"] for m in missing], ["KB5135566"])

    def test_each_once(self):
        self.assertEqual(len(update_comparison.not_offered(self.rows(CU_DEC, CU_DEC), [])), 1)


def row(revision, latest_revision=7462, node_month=date(2026, 11, 1), latest_month=date(2026, 12, 1)):
    return {"revision": revision, "latest_revision": latest_revision, "build": 26200, "product": "Windows 11 Version 25H2",
            "latest_kb": "5135566", "latest_month": latest_month, "node_month": node_month,
            "latest_released": datetime(2026, 12, 8, 18, tzinfo=timezone.utc), "oldest_month": date(2024, 12, 1)}


class BehindTests(unittest.TestCase):
    def test_one_month_behind(self):
        state = msrc.behind_state(row(7171))
        self.assertEqual((state["latest_kb"], state["latest_month"], state["node_month"], state["months_behind"], state["up_to_date"]),
                         ("KB5135566", "2026-12", "2026-11", 1, False))
        self.assertEqual((state["latest_build"], state["node_build"]), ("10.0.26200.7462", "10.0.26200.7171"))

    def test_up_to_date_and_newer(self):
        for revision in (7462, 7500):  # a preview build after the last Patch Tuesday counts as up to date
            state = msrc.behind_state(row(revision))
            self.assertEqual((state["up_to_date"], state["months_behind"], state["node_month"]), (True, 0, "2026-12"))

    def test_across_a_year_and_older_than_kept(self):
        self.assertEqual(msrc.behind_state(row(5000, node_month=date(2025, 10, 1)))["months_behind"], 14)
        old = msrc.behind_state(row(10, node_month=None))
        self.assertEqual((old["months_behind"], old["node_month"], old["oldest_month"]), (None, None, "2024-12"))

    def test_same_month_older_build(self):
        self.assertEqual(msrc.behind_state(row(7400, node_month=date(2026, 12, 1)))["months_behind"], 0)


class OneStatementTests(unittest.IsolatedAsyncioTestCase):
    async def test_many_nodes_one_statement(self):
        conn = AsyncMock()
        ids = [f"00000000-0000-4000-8000-{i:012d}" for i in range(500)]
        conn.fetch.return_value = [{**row(7171), "node_id": ids[0]}]
        conn.fetchval.return_value = date(2026, 12, 1)
        result = await msrc.behind_microsoft(conn, ids)
        self.assertEqual(conn.fetch.await_count, 1)
        self.assertEqual(conn.fetchval.await_count, 1)  # the newest stored month: once for all nodes
        self.assertEqual(len(conn.fetch.await_args.args[1]), 500)
        self.assertEqual(list(result), [ids[0]])

    async def test_no_nodes_no_statement(self):
        conn = AsyncMock()
        self.assertEqual(await msrc.behind_microsoft(conn, []), {})
        conn.fetch.assert_not_awaited()

    async def test_kb_facts_one_statement(self):
        conn = AsyncMock()
        conn.fetch.return_value = [
            {"kb_id": "KB5135566", "document_id": "2026-Dec", "initial_release": datetime(2026, 12, 8, tzinfo=timezone.utc),
             "product": "Windows 11 Version 25H2 for x64-based Systems", "cves": 63}]
        facts = await msrc.kb_facts(conn, ["KB5135566", "KB890830", "UPDATE-12345678", None])
        self.assertEqual(conn.fetch.await_count, 1)
        self.assertEqual(conn.fetch.await_args.args[1], ["5135566", "890830"])
        self.assertEqual(facts["KB5135566"], {"month": "2026-12", "released": "2026-12-08T00:00:00+00:00",
                                              "product": "Windows 11 Version 25H2 for x64-based Systems", "cves": 63})


if __name__ == "__main__":
    unittest.main()
