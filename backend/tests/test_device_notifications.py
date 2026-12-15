"""Device notifications: settings validation, fleet -> group -> node resolution with origin, the policy the
agent gets with a job, the agent's restart reports and how the node page shows a postponed restart."""
import unittest
from datetime import datetime, timedelta, timezone

import device_notifications as dn
import node_reboot

NOW = datetime(2026, 12, 9, 0, 0, tzinfo=timezone.utc)
JOB = "11111111-2222-4333-8444-555555555555"
GROUP_A = {"id": "aaaaaaaa-0000-4000-8000-000000000001", "name": "Berlin"}
GROUP_B = {"id": "aaaaaaaa-0000-4000-8000-000000000002", "name": "Accounting"}


class ResolveTests(unittest.TestCase):
    def test_built_in_defaults_without_any_level(self):
        r = dn.resolve(None, None, None)
        self.assertEqual(r["values"], dn.DEFAULTS)
        self.assertTrue(all(o["source"] == "default" for o in r["origins"].values()))

    def test_node_wins_then_group_then_fleet(self):
        fleet = {"max_postpones": 5, "deadline_hours": 48, "restart_show": False}
        groups = [{**GROUP_A, "settings": {"max_postpones": 2, "deadline_hours": 12}}]
        node = {"max_postpones": 1}
        r = dn.resolve(node, groups, fleet)
        self.assertEqual(r["values"]["max_postpones"], 1)
        self.assertEqual(r["origins"]["max_postpones"], {"source": "node", "group": None})
        self.assertEqual(r["values"]["deadline_hours"], 12)
        self.assertEqual(r["origins"]["deadline_hours"]["source"], "group")
        self.assertEqual(r["origins"]["deadline_hours"]["group"], {"id": GROUP_A["id"], "name": "Berlin"})
        self.assertIs(r["values"]["restart_show"], False)
        self.assertEqual(r["origins"]["restart_show"]["source"], "fleet")
        self.assertEqual(r["origins"]["final_countdown_minutes"]["source"], "default")

    def test_first_group_in_order_decides_each_field(self):
        # the SQL orders the groups nearest first, then by name: the first one that sets a field decides it
        groups = [{**GROUP_B, "settings": {"deadline_hours": 8}},
                  {**GROUP_A, "settings": {"deadline_hours": 72, "max_postpones": 9}}]
        r = dn.resolve(None, groups, None)
        self.assertEqual(r["values"]["deadline_hours"], 8)
        self.assertEqual(r["origins"]["deadline_hours"]["group"]["name"], "Accounting")
        self.assertEqual(r["values"]["max_postpones"], 9)
        self.assertEqual(r["origins"]["max_postpones"]["group"]["name"], "Berlin")

    def test_linux_has_no_active_hours(self):
        groups = [{**GROUP_A, "settings": {"deadline_mode": "active_hours"}}]
        r = dn.resolve(None, groups, None, linux=True)
        self.assertEqual(r["values"]["deadline_mode"], "deadline")
        self.assertEqual(r["origins"]["deadline_mode"], {"source": "group", "group": {"id": GROUP_A["id"], "name": "Berlin"},
                                                         "configured": "active_hours", "note": "linux_no_active_hours"})
        self.assertEqual(dn.agent_policy(r["values"])["deadline_mode"], "deadline")
        # the node's own value stays stored as it is; Windows keeps the mode; other modes stay on Linux
        self.assertEqual(dn.resolve({"deadline_mode": "active_hours"}, None, None, linux=True)["origins"]["deadline_mode"]["source"], "node")
        self.assertEqual(dn.resolve(None, groups, None)["values"]["deadline_mode"], "active_hours")
        r = dn.resolve(None, None, {"deadline_mode": "maintenance_window"}, linux=True)
        self.assertEqual((r["values"]["deadline_mode"], "note" in r["origins"]["deadline_mode"]), ("maintenance_window", False))

    def test_json_text_from_the_database(self):
        r = dn.resolve('{"enabled": false}', '[{"id": "x", "name": "g", "settings": {"max_postpones": 0}}]', "{}")
        self.assertIs(r["values"]["enabled"], False)
        self.assertEqual(r["values"]["max_postpones"], 0)


class AgentPolicyTests(unittest.TestCase):
    def test_defaults(self):
        p = dn.agent_policy(dict(dn.DEFAULTS))
        self.assertEqual(p["restart"], {"show": True, "text": None})
        self.assertEqual(p["postpone_steps"], [15, 30, 60, 240, 480])
        self.assertEqual((p["max_postpones"], p["deadline_hours"], p["final_countdown_minutes"]), (3, 72, 15))
        self.assertEqual(p["screen_share"], {"consent": False, "show": True, "text": None})
        # users may leave the restart to themselves, bounded by the deadline
        self.assertIs(p["user_cancel"], True)

    def test_user_cancel_off(self):
        self.assertIs(dn.agent_policy({**dn.DEFAULTS, "user_cancel": False})["user_cancel"], False)
        self.assertEqual(dn.parse_settings({"settings": {"user_cancel": False}}), {"user_cancel": False})
        with self.assertRaises(ValueError):
            dn.parse_settings({"settings": {"user_cancel": "no"}})

    def test_all_off_hides_every_kind_but_not_the_consent(self):
        p = dn.agent_policy({**dn.DEFAULTS, "enabled": False, "screen_share_consent": True})
        self.assertFalse(p["restart"]["show"])
        self.assertFalse(p["update_installed"]["show"])
        self.assertEqual(p["screen_share"], {"consent": True, "show": True, "text": None})
        # the deadline is in the policy whatever is shown: hidden notifications never hide it
        self.assertEqual(p["deadline_hours"], 72)

    def test_no_consent_notice_follows_its_switch(self):
        p = dn.agent_policy({**dn.DEFAULTS, "screen_share_show": False})
        self.assertEqual(p["screen_share"]["show"], False)

    def test_steps_are_sorted_and_known(self):
        p = dn.agent_policy({**dn.DEFAULTS, "postpone_steps": [480, 15, 15, 7]})
        self.assertEqual(p["postpone_steps"], [15, 480])

    def test_which_jobs_carry_the_policy(self):
        self.assertTrue(dn.payload_needs_policy("reboot", {"action": "reboot", "at": "x"}))
        self.assertFalse(dn.payload_needs_policy("reboot", {"action": "cancel"}))
        self.assertTrue(dn.payload_needs_policy("patch_install", {"reboot_policy": "schedule"}))
        self.assertTrue(dn.payload_needs_policy("patch_install", {"reboot_policy": "force"}))
        self.assertFalse(dn.payload_needs_policy("patch_install", {"reboot_policy": "no_reboot"}))
        self.assertFalse(dn.payload_needs_policy("patch_install", {}))

    def test_deadline_mode_grace_and_away(self):
        self.assertEqual((dn.DEFAULTS["deadline_mode"], dn.DEFAULTS["grace_hours"], dn.DEFAULTS["away_hours"]),
                         ("deadline", 24, 24))
        self.assertEqual(dn.parse_settings({"settings": {"deadline_mode": "maintenance_window", "grace_hours": 0,
                                                         "away_hours": 48}}),
                         {"deadline_mode": "maintenance_window", "grace_hours": 0, "away_hours": 48})
        for bad in ({"deadline_mode": "weekend"}, {"grace_hours": 169}, {"away_hours": 0}, {"grace_hours": True}):
            with self.assertRaises(ValueError):
                dn.parse_settings({"settings": bad})
        values = dn.resolve(None, None, None)["values"]
        policy = dn.agent_policy(values)
        self.assertEqual((policy["deadline_mode"], policy["grace_hours"], policy["away_hours"]), ("deadline", 24, 24))
        self.assertNotIn("maintenance_windows", policy)
        window = {"days": [1, 2, 3, 4, 5], "start": "22:00", "end": "04:00", "timezone": "Europe/Berlin"}
        policy = dn.agent_policy({**values, "deadline_mode": "maintenance_window"}, [window])
        self.assertEqual(policy["maintenance_windows"], [window])
        # no window for the node: an empty list - the agent restarts at the deadline
        self.assertEqual(dn.agent_policy({**values, "deadline_mode": "maintenance_window"}, [])["maintenance_windows"], [])

    def test_the_report_carries_why_the_deadline_is_then(self):
        r = dn.parse_report({"state": "planned", "restart_at": "2026-12-09T01:30:00Z", "deadline": "2026-12-09T17:00:00Z",
                             "deadline_reason": "active_hours"})
        self.assertEqual(r["deadline_reason"], "active_hours")
        self.assertIsNone(dn.parse_report({"state": "planned", "restart_at": "2026-12-09T01:30:00Z"})["deadline_reason"])
        with self.assertRaises(ValueError):
            dn.parse_report({"state": "planned", "restart_at": "2026-12-09T01:30:00Z", "deadline_reason": "whenever"})

    def test_a_kept_plan_is_checked_with_the_server(self):
        job = "11111111-2222-4333-8444-555555555555"
        mine = {"id": job, "status": "success", "queued_at": "2026-12-12T08:00:00+00:00"}
        reboot = {"id": job, "status": "success", "queued_at": "2026-12-12T08:00:00+00:00", "action": "reboot"}
        self.assertEqual(node_reboot.plan_status(job, mine, reboot), "current")
        cancel = {"id": "22222222-2222-4333-8444-555555555555", "status": "success",
                  "queued_at": "2026-12-12T10:00:00+00:00", "action": "cancel"}
        self.assertEqual(node_reboot.plan_status(job, mine, cancel), "cancelled")
        self.assertEqual(node_reboot.plan_status(job, mine, {**cancel, "action": "reboot"}), "superseded")
        self.assertEqual(node_reboot.plan_status(job, {**mine, "status": "cancelled"}, reboot), "cancelled")
        self.assertEqual(node_reboot.plan_status(job, None, reboot), "unknown")
        self.assertEqual(node_reboot.plan_status(None, None, None), "unknown")
        # an installation's plan without a later reboot job stays
        self.assertEqual(node_reboot.plan_status(job, mine, None), "current")
        self.assertEqual(dn.parse_report({"state": "cancelled", "reason": "cancelled on the server\n"})["reason"],
                         "cancelled on the server")

    def test_the_payload_names_who_created_the_job(self):
        # the agent's restart comment (event 1074): "Octofleet: restart planned by admin (job ...)"
        payload = dn.with_policy({"action": "reboot"}, {"deadline_hours": 72}, "admin")
        self.assertEqual(payload, {"action": "reboot", "notifications": {"deadline_hours": 72}, "requested_by": "admin"})
        self.assertNotIn("requested_by", dn.with_policy({"action": "reboot"}, {}, None))
        self.assertFalse(dn.payload_needs_policy("run", {"reboot_policy": "force"}))
        self.assertFalse(dn.payload_needs_policy("reboot", "not a dict"))
        self.assertEqual(dn.with_policy({"a": 1}, {"b": 2}), {"a": 1, "notifications": {"b": 2}})


class ParseSettingsTests(unittest.TestCase):
    def test_valid_fields(self):
        s = dn.parse_settings({"settings": {"enabled": False, "postpone_steps": [60, 15], "max_postpones": 0,
                                            "deadline_hours": 336, "final_countdown_minutes": 5,
                                            "restart_text": "  Please\nsave  your work ", "screen_share_consent": True}})
        self.assertEqual(s, {"enabled": False, "postpone_steps": [15, 60], "max_postpones": 0, "deadline_hours": 336,
                             "final_countdown_minutes": 5, "restart_text": "Please save your work",
                             "screen_share_consent": True})

    def test_null_inherits(self):
        self.assertEqual(dn.parse_settings({"settings": {"enabled": None, "restart_text": None, "max_postpones": None}}), {})

    def test_invalid(self):
        for bad in ({"settings": {"unknown": 1}}, {"settings": {"enabled": "yes"}}, {"settings": {"max_postpones": 21}},
                    {"settings": {"deadline_hours": 0}}, {"settings": {"final_countdown_minutes": 4}},
                    {"settings": {"postpone_steps": [10]}}, {"settings": {"postpone_steps": [True]}},
                    {"settings": {"max_postpones": True}}, {"settings": {"restart_text": 5}},
                    {"settings": {"restart_text": "x" * 301}}, {"settings": []}, {}, None):
            with self.assertRaises(ValueError, msg=bad):
                dn.parse_settings(bad)


class ParseReportTests(unittest.TestCase):
    def test_postpone(self):
        r = dn.parse_report({"state": "postponed", "job_id": JOB, "planned_at": "2026-12-08T22:00:00Z",
                             "restart_at": "2026-12-09T01:30:00+00:00", "deadline": "2026-12-09T06:00:00Z",
                             "postpones_used": 2, "postpones_max": 3, "postponed_by": "CONTOSO\\anna\x07",
                             "postponed_at": "2026-12-08T23:58:00Z"})
        self.assertEqual(r["state"], "postponed")
        self.assertEqual(r["restart_at"], datetime(2026, 12, 9, 1, 30, tzinfo=timezone.utc))
        self.assertEqual(r["postponed_by"], "CONTOSO\\anna")
        self.assertEqual((r["postpones_used"], r["postpones_max"]), (2, 3))

    def test_invalid(self):
        for bad in ({"state": "maybe"}, {"state": "planned"}, {"state": "planned", "restart_at": "soon"},
                    {"state": "cancelled", "job_id": "x"}, {"state": "postponed", "restart_at": "2026-12-09T01:30:00Z",
                                                          "postpones_used": -1}, {"state": "cancelled", "postponed_by": 5},
                    None):
            with self.assertRaises(ValueError, msg=bad):
                dn.parse_report(bad)

    def test_left_to_user(self):
        r = dn.parse_report({"state": "postponed", "restart_at": "2026-12-11T22:00:00Z", "deadline": "2026-12-11T22:00:00Z",
                             "left_to_user": True, "postponed_by": "CONTOSO\\anna"})
        self.assertIs(r["left_to_user"], True)
        self.assertIs(dn.parse_report({"state": "planned", "restart_at": "2026-12-11T22:00:00Z"})["left_to_user"], False)
        for bad in ({"state": "planned", "restart_at": "2026-12-11T22:00:00Z", "left_to_user": True},
                    {"state": "postponed", "restart_at": "2026-12-11T22:00:00Z", "left_to_user": "yes"}):
            with self.assertRaises(ValueError, msg=bad):
                dn.parse_report(bad)

    def test_restart_never_past_the_deadline(self):
        r = dn.parse_report({"state": "postponed", "restart_at": "2026-12-12T03:00:00Z", "deadline": "2026-12-11T22:00:00Z"})
        self.assertEqual(r["restart_at"], datetime(2026, 12, 11, 22, 0, tzinfo=timezone.utc))

    def test_failed_report(self):
        r = dn.parse_report({"state": "failed", "restart_at": "2026-12-12T16:31:19Z", "error": "error 1191:\r\nusers signed on",
                             "error_code": 1191, "failed_at": "2026-12-12T16:20:07Z"})
        self.assertEqual((r["state"], r["error"], r["error_code"]), ("failed", "error 1191: users signed on", 1191))
        self.assertEqual(r["failed_at"], datetime(2026, 12, 12, 16, 20, 7, tzinfo=timezone.utc))
        # no text, no time: a plain text and now
        r = dn.parse_report({"state": "failed", "restart_at": "2026-12-12T16:31:19Z"})
        self.assertEqual((r["error"], r["error_code"]), ("restart failed", None))
        self.assertIsNotNone(r["failed_at"])
        self.assertEqual(len(dn.parse_report({"state": "failed", "restart_at": "2026-12-12T16:31:19Z", "error": "x" * 400})["error"]), 300)
        # other states carry no error; nulls (the agent sends them) are fine
        self.assertIsNone(dn.parse_report({"state": "planned", "restart_at": "2026-12-12T16:31:19Z", "error": None,
                                           "error_code": None})["error"])
        for bad in ({"state": "failed"}, {"state": "failed", "restart_at": "2026-12-12T16:31:19Z", "error_code": "1191"},
                    {"state": "failed", "restart_at": "2026-12-12T16:31:19Z", "error_code": True},
                    {"state": "failed", "restart_at": "2026-12-12T16:31:19Z", "error": 5},
                    {"state": "planned", "restart_at": "2026-12-12T16:31:19Z", "error": "x"},
                    {"state": "restarted", "error_code": 5}):
            with self.assertRaises(ValueError, msg=bad):
                dn.parse_report(bad)

    def test_cancel_and_restarted_need_no_time(self):
        self.assertEqual(dn.parse_report({"state": "cancelled"})["restart_at"], None)
        self.assertEqual(dn.parse_report({"state": "restarted"})["state"], "restarted")


def report(**kw):
    base = {"node_id": "n", "job_id": JOB, "state": "postponed", "planned_at": "2026-12-08T22:00:00+00:00",
            "restart_at": "2026-12-09T01:30:00+00:00", "deadline": "2026-12-09T06:00:00+00:00",
            "postpones_used": 2, "postpones_max": 3, "postponed_by": "CONTOSO\\anna",
            "postponed_at": "2026-12-08T23:58:00+00:00", "updated_at": "2026-12-08T23:58:01+00:00"}
    return {**base, **kw}


class RebootStateWithReportTests(unittest.TestCase):
    job = {"id": JOB, "status": "success", "completed_at": "2026-12-08T21:00:00+00:00",
           "queued_at": "2026-12-08T20:59:00+00:00", "payload": {"action": "reboot", "at": "2026-12-08T22:00:00Z"}}

    def test_postponed_reboot_job_shows_the_new_time_and_the_postpone(self):
        s = node_reboot.reboot_state(self.job, None, NOW, report())
        self.assertEqual(s["state"], "restarting")
        self.assertEqual(s["restart_at"], "2026-12-09T01:30:00+00:00")
        self.assertEqual(s["job_id"], JOB)
        self.assertEqual(s["postpone"]["by"], "CONTOSO\\anna")
        self.assertEqual((s["postpone"]["used"], s["postpone"]["max"]), (2, 3))
        self.assertEqual(s["postpone"]["deadline"], "2026-12-09T06:00:00+00:00")

    def test_left_to_user_shows_the_deadline(self):
        s = node_reboot.reboot_state(self.job, None, NOW, report(restart_at="2026-12-09T06:00:00+00:00", left_to_user=True,
                                                                 postpones_used=0))
        self.assertEqual(s["state"], "restarting")
        self.assertEqual(s["restart_at"], "2026-12-09T06:00:00+00:00")
        self.assertIs(s["postpone"]["left_to_user"], True)
        self.assertEqual(s["postpone"]["deadline"], "2026-12-09T06:00:00+00:00")

    def test_cancel_hides_the_restart_only_once_the_agent_confirmed_it(self):
        cancel = {"id": "33333333-2222-4333-8444-555555555555", "status": "pending", "completed_at": None,
                  "queued_at": "2026-12-09T00:10:00+00:00", "payload": {"action": "cancel"}}
        for status in ("pending", "running", "failed"):
            s = node_reboot.reboot_state({**cancel, "status": status}, None, NOW, report())
            self.assertEqual(s and s["restart_at"], "2026-12-09T01:30:00+00:00", status)
        # the agent ran the cancel after its report: confirmed (it reports "cancelled" too)
        done = {**cancel, "status": "success", "completed_at": "2026-12-09T00:11:00+00:00"}
        self.assertIsNone(node_reboot.reboot_state(done, None, NOW, report()))
        self.assertIsNone(node_reboot.reboot_state(done, None, NOW, report(state="cancelled",
                                                                           updated_at="2026-12-09T00:11:01+00:00")))
        # a newer report (planned again after the cancel) shows again
        s = node_reboot.reboot_state(done, None, NOW, report(updated_at="2026-12-09T00:20:00+00:00"))
        self.assertEqual(s["state"], "restarting")

    def test_installation_restart_without_reboot_job(self):
        install_job = "99999999-2222-4333-8444-555555555555"
        s = node_reboot.reboot_state(None, None, NOW, report(job_id=install_job, state="planned", postpones_used=0))
        self.assertEqual(s, {"state": "restarting", "job_id": install_job, "restart_at": "2026-12-09T01:30:00+00:00",
                             "deadline": "2026-12-09T06:00:00+00:00", "deadline_reason": None})

    def test_the_node_line_names_the_forced_time_and_why(self):
        s = node_reboot.reboot_state(None, None, NOW, report(state="planned", postpones_used=0, deadline_reason="active_hours"))
        self.assertEqual((s["deadline"], s["deadline_reason"]), ("2026-12-09T06:00:00+00:00", "active_hours"))

    def test_newer_reboot_job_wins_over_an_older_report(self):
        newer = {**self.job, "id": "22222222-2222-4333-8444-555555555555", "status": "pending",
                 "queued_at": "2026-12-09T00:00:00+00:00"}
        s = node_reboot.reboot_state(newer, None, NOW, report(job_id=None))
        self.assertEqual(s["state"], "scheduled")

    def test_report_gone_once_the_node_reported_after_the_restart(self):
        self.assertIsNone(node_reboot.reboot_state(self.job, "2026-12-09T01:40:00+00:00", NOW + timedelta(hours=2),
                                                   report()))

    def test_report_expires_after_the_grace_time(self):
        self.assertIsNone(node_reboot.restart_from_report(report(), self.job, None, NOW + timedelta(hours=4)))

    def test_failed_restart_stays_shown_with_the_failure(self):
        failed = report(state="failed", postpones_used=0, restart_at="2026-12-09T01:30:00+00:00", error="error 1191: users signed on",
                        error_code=1191, failed_at="2026-12-09T01:30:02+00:00")
        # after the restart time, the node keeps reporting (it did not restart), past the grace time: still shown
        later = NOW + timedelta(hours=6)
        s = node_reboot.reboot_state(self.job, "2026-12-09T02:00:00+00:00", later, failed)
        self.assertEqual(s["state"], "restarting")
        self.assertEqual(s["restart_at"], "2026-12-09T01:30:00+00:00")
        self.assertEqual(s["failed"], {"at": "2026-12-09T01:30:02+00:00", "error": "error 1191: users signed on", "code": 1191})
        # until a cancel the agent confirmed, or a newer reboot job
        cancel = {"id": "33333333-2222-4333-8444-555555555555", "status": "success", "completed_at": "2026-12-09T03:00:00+00:00",
                  "queued_at": "2026-12-09T02:59:00+00:00", "payload": {"action": "cancel"}}
        self.assertIsNone(node_reboot.reboot_state(cancel, None, later, failed))
        self.assertEqual(node_reboot.reboot_state({**cancel, "status": "pending"}, None, later, failed)["failed"]["code"], 1191)
        newer = {**self.job, "id": "22222222-2222-4333-8444-555555555555", "status": "pending", "queued_at": "2026-12-09T03:00:00+00:00"}
        self.assertNotIn("failed", node_reboot.reboot_state(newer, None, later, failed))
        # a planned report has no failure
        self.assertNotIn("failed", node_reboot.reboot_state(self.job, None, NOW, report()))

    def test_cancelled_and_restarted_reports_end_the_state(self):
        self.assertIsNone(node_reboot.reboot_state(self.job, None, NOW, report(state="cancelled")))
        # restarted: the job's own rule applies (the node has not reported its search yet: still restarting)
        s = node_reboot.reboot_state(self.job, None, datetime(2026, 12, 8, 22, 5, tzinfo=timezone.utc),
                                     report(state="restarted"))
        self.assertEqual(s["state"], "restarting")
        self.assertNotIn("postpone", s)


    def test_notice_delivery_is_shown_with_the_restart(self):
        s = node_reboot.reboot_state(self.job, None, NOW, report(notice="nobody_signed_on", notice_at="2026-12-08T22:00:05+00:00"))
        self.assertEqual(s["notice"], {"state": "nobody_signed_on", "at": "2026-12-08T22:00:05+00:00"})
        # an older agent reports no notice: none on the node page (not "unknown")
        self.assertNotIn("notice", node_reboot.reboot_state(self.job, None, NOW, report()))
        self.assertNotIn("notice", node_reboot.reboot_state(self.job, None, NOW, report(notice=None, notice_at=None)))


class CancelRequesterTests(unittest.TestCase):
    def test_only_a_reboot_cancel_names_its_creator(self):
        self.assertEqual(dn.with_cancel_requester("reboot", {"action": "cancel"}, "admin"), {"action": "cancel", "requested_by": "admin"})
        self.assertEqual(dn.with_cancel_requester("reboot", {"action": "cancel"}, None), {"action": "cancel"})
        self.assertEqual(dn.with_cancel_requester("reboot", {"action": "reboot"}, "admin"), {"action": "reboot"})
        self.assertEqual(dn.with_cancel_requester("run", {"action": "cancel"}, "admin"), {"action": "cancel"})

class ParseNoticeTests(unittest.TestCase):
    def test_valid(self):
        n = dn.parse_notice({"state": "notice", "job_id": JOB, "notice": "shown", "notice_at": "2026-12-13T13:25:00Z"})
        self.assertEqual((n["job_id"], n["notice"]), (JOB, "shown"))
        self.assertEqual(n["notice_at"].isoformat(), "2026-12-13T13:25:00+00:00")
        self.assertIsNone(dn.parse_notice({"state": "notice", "notice": "disconnected_only"})["job_id"])
        self.assertIsNotNone(dn.parse_notice({"state": "notice", "notice": "helper_failed"})["notice_at"])

    def test_invalid(self):
        for bad in ({"state": "notice"}, {"state": "notice", "notice": "unknown"}, {"state": "planned", "notice": "shown"},
                    {"state": "notice", "notice": "shown", "job_id": "x"}, {"state": "notice", "notice": "shown", "notice_at": "soon"}):
            with self.assertRaises(ValueError, msg=bad):
                dn.parse_notice(bad)
        with self.assertRaises(ValueError):
            dn.parse_report({"state": "notice", "notice": "shown"})


if __name__ == "__main__":
    unittest.main()
