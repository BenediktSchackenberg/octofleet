"""The node's planned reboot, whoever ordered it (node_reboot.planned_reboot): the reboot an installation scheduled
shows like one from the Reboot button, and a reboot job created after the installation decides instead."""
import unittest
from datetime import datetime, timedelta, timezone

from node_reboot import install_state, planned_reboot

T = datetime(2026, 12, 11, 15, 41, 5, tzinfo=timezone.utc)  # installation finished
AT = "2026-12-11T17:30:00.000Z"                               # the reboot time chosen in the installation
WIN_OUT = '=== MAIN COMMAND ===\n{"installed":["KB5143579"],"failed":[],"reboot_required":true,"error":null}\n'


def install(**extra):
    return {"id": "i1", "status": "success", "completed_at": T.isoformat(), "reboot_policy": "schedule",
            "reboot_schedule_time": AT, "output": WIN_OUT, **extra}


def reboot_job(queued, action=None, status="success", at=None):
    payload = {"action": action} if action else {"action": "reboot", "at": at or (queued + timedelta(minutes=10)).isoformat()}
    return {"id": "r1", "status": status, "completed_at": (queued + timedelta(seconds=5)).isoformat(),
            "queued_at": queued.isoformat(), "payload": payload}


def planned(last_reboot=None, last_install=None, now=T + timedelta(minutes=5), scanned=T - timedelta(seconds=10)):
    return planned_reboot(last_reboot, last_install, scanned, scanned, True, None, now)


class PlannedReboot(unittest.TestCase):
    def test_an_installation_reboot_is_the_planned_reboot(self):
        state = planned(last_install=install())
        self.assertEqual(state, {"state": "restarting", "job_id": "i1", "restart_at": "2026-12-11T17:30:00+00:00",
                                 "source": "installation"})

    def test_no_reboot_ordered_or_none_needed(self):
        self.assertIsNone(planned(last_install=install(reboot_policy="no_reboot")))
        self.assertIsNone(planned(last_install=install(output='{"installed":["KB1"],"reboot_required":false}')))
        self.assertIsNone(planned())

    def test_over_once_the_node_searched_after_it(self):
        self.assertIsNone(planned(last_install=install(), now=datetime(2026, 12, 11, 17, 35, tzinfo=timezone.utc),
                                  scanned=datetime(2026, 12, 11, 17, 34, tzinfo=timezone.utc)))

    def test_cancelled_after_the_installation(self):
        cancel = reboot_job(T + timedelta(minutes=2), action="cancel")
        # nothing planned any more; the installation still needs its restart
        self.assertIsNone(planned(cancel, install()))
        self.assertEqual(install_state(install(), T - timedelta(seconds=10), True, T + timedelta(minutes=5), None, cancel),
                         {"state": "awaiting_restart", "job_id": "i1"})

    def test_unfinished_or_failed_cancel_keeps_the_installation_reboot(self):
        for status in ("pending", "running", "failed", "cancelled", "timeout"):
            with self.subTest(status=status):
                cancel = reboot_job(T + timedelta(minutes=2), action="cancel", status=status)
                self.assertEqual(planned(cancel, install())["source"], "installation")

    def test_failed_replacement_reboot_keeps_the_installation_reboot(self):
        for status in ("failed", "cancelled", "timeout"):
            with self.subTest(status=status):
                job = reboot_job(T + timedelta(minutes=2), status=status)
                self.assertEqual(planned(job, install())["source"], "installation")

    def test_a_reboot_job_after_the_installation_replaces_its_reboot(self):
        job = reboot_job(T + timedelta(minutes=2))
        state = planned(job, install())
        self.assertEqual((state["source"], state["job_id"], state["state"]), ("reboot", "r1", "restarting"))
        self.assertIsNone(install_state(install(), T - timedelta(seconds=10), True, T + timedelta(minutes=5), None, job))

    def test_an_older_reboot_job_does_not_hide_the_installation(self):
        old = reboot_job(T - timedelta(hours=3), at=(T - timedelta(hours=3) + timedelta(minutes=1)).isoformat())
        state = planned(old, install())
        self.assertEqual((state["source"], state["restart_at"]), ("installation", "2026-12-11T17:30:00+00:00"))

    def test_reboot_job_without_queued_at_changes_nothing(self):
        job = reboot_job(T + timedelta(minutes=2))
        del job["queued_at"]
        self.assertEqual(planned(job, install())["source"], "installation")


if __name__ == "__main__":
    unittest.main()
