"""Windows patch_install results: the result object behind the job output's header, outcomes per KB."""
import unittest
from datetime import date, datetime, timezone

import hotfix_dates
import job_results
import patch_outcomes
from routers.patches import search_is_stale, update_id

NEW = ('=== MAIN COMMAND ===\n'
       '{"installed":["KB5132999"],"failed":["KB5133000"],"reboot_required":true,"error":null,'
       '"note":"KB5130001 replaced by KB5132061; KB890830 already installed (2026-12-01)",'
       '"outcomes":{"KB5130001":{"outcome":"replaced","replaced_by":"KB5132061","date":null},'
       '"KB890830":{"outcome":"already_installed","replaced_by":null,"date":"2026-12-01T15:29:00Z"},'
       '"KB5132999":{"outcome":"installed","replaced_by":null,"date":null},'
       '"KB5133000":{"outcome":"failed","replaced_by":null,"date":null}},'
       '"details":{"KB5133000":{"result_code":4,"hresult":"0x800F0823","source":"history","hint":"restart first"}}}\n')
OLD = '=== MAIN COMMAND ===\n{"installed":["KB5007651","KB890830"],"failed":[],"reboot_required":false,"error":null}\n'


class ResultObjectTests(unittest.TestCase):
    def test_after_the_header_line(self):
        # json.loads of the whole output failed on the header: the installed KBs were never read
        self.assertEqual(job_results.patch_install_output(OLD)["installed"], ["KB5007651", "KB890830"])
        self.assertTrue(patch_outcomes.result_object(NEW)["reboot_required"])

    def test_last_json_object_line_wins(self):
        out = '=== PRE-SCRIPT ===\n{"x": 1}\n=== MAIN COMMAND ===\n{"installed": ["KB1"]}\n=== POST-SCRIPT ===\ndone\n'
        self.assertEqual(patch_outcomes.result_object(out), {"installed": ["KB1"]})

    def test_nothing_usable(self):
        for out in (None, "", "=== MAIN COMMAND ===\nReboot required: no\n", "[1, 2]", '{"installed": [', "{not json}"):
            self.assertEqual(patch_outcomes.result_object(out), {}, out)


class OutcomeTests(unittest.TestCase):
    def test_new_agent(self):
        o = patch_outcomes.outcomes(patch_outcomes.result_object(NEW))
        self.assertEqual(o["KB5130001"]["outcome"], "replaced")
        self.assertEqual(o["KB5130001"]["replaced_by"], "KB5132061")
        self.assertEqual(o["KB890830"]["installed_at"], datetime(2026, 12, 1, 15, 29, tzinfo=timezone.utc))
        self.assertEqual(o["KB5133000"]["outcome"], "failed")
        self.assertEqual((o["KB5133000"]["hresult"], o["KB5133000"]["hint"]), ("0x800F0823", "restart first"))
        self.assertIsNone(o["KB5132999"]["hresult"])

    def test_old_agent(self):
        o = patch_outcomes.outcomes(patch_outcomes.result_object(OLD))
        self.assertEqual({k: v["outcome"] for k, v in o.items()}, {"KB5007651": "installed", "KB890830": "installed"})

    def test_not_started(self):
        # seen 2026-12-11: SQL Server setup refused to run (0x8024000B), Windows cancelled the rest (result code 0)
        today = {"installed": ["KB5143580"], "failed": ["KB5136062", "KB5007651"],
                 "outcomes": {"KB5143580": {"outcome": "installed"}, "KB5136062": {"outcome": "failed"},
                              "KB5007651": {"outcome": "failed"}},
                 "details": {"KB5136062": {"result_code": 5, "hresult": "0x8024000B", "source": "installer", "hint": None},
                             "KB5007651": {"result_code": 0, "hresult": "0x00000000", "source": "installer", "hint": None}}}
        o = patch_outcomes.outcomes(today)
        self.assertEqual((o["KB5136062"]["outcome"], o["KB5136062"]["hresult"]), ("failed", "0x8024000B"))
        self.assertEqual((o["KB5007651"]["outcome"], o["KB5007651"]["hresult"]), ("not_started", None))
        # the same from the lists only (no outcomes), and from a newer agent that says so with its reason
        del today["outcomes"]
        self.assertEqual(patch_outcomes.outcomes(today)["KB5007651"]["outcome"], "not_started")
        newer = {"failed": ["KB5007651"], "outcomes": {"KB5007651": {"outcome": "not_started", "hint": "stopped after KB5136062 failed"}},
                 "details": {"KB5007651": {"result_code": 0, "hresult": "0x00000000", "source": "installer",
                                           "hint": "stopped after KB5136062 failed"}}}
        self.assertEqual((patch_outcomes.outcomes(newer)["KB5007651"]["outcome"], patch_outcomes.outcomes(newer)["KB5007651"]["hint"]),
                         ("not_started", "stopped after KB5136062 failed"))
        # code 0 from the history (not the installer) stays failed
        history = {"failed": ["KB1"], "details": {"KB1": {"result_code": 0, "hresult": "0x00000000", "source": "history"}}}
        self.assertEqual(patch_outcomes.outcomes(history)["KB1"]["outcome"], "failed")
        # a postponed SQL Server update keeps its reason
        later = {"outcomes": {"KB5136062": {"outcome": "postponed", "hint": "restart the node, then install it again"}}}
        self.assertEqual(patch_outcomes.outcomes(later)["KB5136062"]["hint"], "restart the node, then install it again")

    def test_bad_values_are_left_out(self):
        o = patch_outcomes.outcomes({"installed": ["KB1", 5, None, ""], "outcomes": {
            "KB2": {"outcome": "exploded"}, "KB3": "replaced", "": {"outcome": "installed"},
            "KB4": {"outcome": "already_installed", "date": "yesterday", "replaced_by": 7}}})
        self.assertEqual(sorted(o), ["KB1", "KB4"])
        self.assertIsNone(o["KB4"]["installed_at"])
        self.assertIsNone(o["KB4"]["replaced_by"])

    def test_bounded(self):
        o = patch_outcomes.outcomes({"installed": [f"KB{i}" for i in range(1000)]})
        self.assertEqual(len(o), patch_outcomes.MAX_PER_RESULT)


class StatusTests(unittest.TestCase):
    def test_statuses_follow_the_agent(self):
        ids = {"a": "already_installed", "b": "replaced", "c": "failed"}
        self.assertEqual(job_results.patch_statuses(["a", "b", "c", "d"], set(), True, ids),
                         {"a": "already_installed", "b": "replaced", "c": "failed", "d": "installed"})
        self.assertEqual(job_results._DEPLOYMENT_STATUS["replaced"], "excluded")
        self.assertEqual(job_results._ENTRY_STATUS["not_offered"], "not_required")
        self.assertEqual(job_results._ENTRY_STATUS["already_installed"], "installed")


class StaleSearchTests(unittest.TestCase):
    NOW = datetime(2026, 12, 1, 18, 26, tzinfo=timezone.utc)

    def test_six_hours(self):
        self.assertFalse(search_is_stale("2026-12-01T15:29:00+00:00", self.NOW))
        self.assertTrue(search_is_stale("2026-12-01T12:25:00+00:00", self.NOW))
        self.assertTrue(search_is_stale(None, self.NOW))
        self.assertTrue(search_is_stale("garbage", self.NOW))
        self.assertFalse(search_is_stale(datetime(2026, 12, 1, 15, 0), self.NOW))  # naive = UTC

    def test_update_id(self):
        self.assertEqual(update_id({"update_id": "6f1c2e4a-1111-4222-8333-944455556666"}), "6f1c2e4a-1111-4222-8333-944455556666")
        for bad in (None, 5, "", "x'; drop", "a" * 100):
            self.assertIsNone(update_id({"update_id": bad}))


class HotfixDateTests(unittest.TestCase):
    TODAY = date(2026, 12, 1)

    def test_future_dates_are_not_stored(self):
        self.assertIsNone(hotfix_dates.installed_on("2026-12-11", self.TODAY))   # 11/12/2026 read the German way
        self.assertEqual(hotfix_dates.installed_on("2026-11-12", self.TODAY).date(), date(2026, 11, 12))
        self.assertIsNotNone(hotfix_dates.installed_on("2026-12-02", self.TODAY))  # time-zone slack
        self.assertEqual(hotfix_dates.installed_on("11/12/2026", self.TODAY).date(), date(2026, 11, 12))  # old agents' raw string

    def test_unusable(self):
        for value in (None, "", "garbage", 5, "12.11.2026"):
            self.assertIsNone(hotfix_dates.installed_on(value, self.TODAY), value)


if __name__ == "__main__":
    unittest.main()
