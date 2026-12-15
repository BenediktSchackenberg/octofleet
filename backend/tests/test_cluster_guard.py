"""Octofleet never restarts a failover cluster node: what the inventory stores, the decision, the reboot request's
skip reason, the agent's blocked_cluster report, the installation's restart held back."""
import json
import unittest
from datetime import datetime, timedelta, timezone

import cluster_guard
import device_notifications as dn
import node_reboot

NOW = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
S2D = {"member": True, "state": "member", "name": "CLU-S2D", "nodes": ["NODE-A", "NODE-B", "NODE-C"],
       "s2d": True, "error": None}
SERVICES = {"total": 2, "running": 2, "services": [{"name": "Spooler", "state": "Running"},
                                                     {"name": "ClusSvc", "state": "Running", "startMode": "Auto"}]}
SERVICES_STOPPED = {"services": [{"name": "ClusSvc", "state": "Stopped", "startMode": "Disabled"}]}


class InventoryTests(unittest.TestCase):
    def test_agent_member(self):
        stored = cluster_guard.from_inventory(S2D, SERVICES)
        self.assertEqual(stored["state"], "member")
        self.assertEqual(stored["name"], "CLU-S2D")
        self.assertIs(stored["s2d"], True)
        self.assertEqual(stored["source"], "agent")
        self.assertTrue(cluster_guard.blocks(stored))

    def test_agent_unknown_is_a_member(self):
        stored = cluster_guard.from_inventory({"member": True, "state": "unknown", "error": "Access denied"}, None)
        self.assertTrue(stored["member"])
        self.assertTrue(cluster_guard.blocks(stored))
        self.assertEqual(cluster_guard.view(stored)["state"], "unknown")

    def test_agent_none(self):
        stored = cluster_guard.from_inventory({"member": False, "state": "none", "nodes": []}, {"services": []})
        self.assertFalse(cluster_guard.blocks(stored))
        self.assertIsNone(cluster_guard.view(stored))

    def test_agent_says_none_but_clussvc_runs(self):
        stored = cluster_guard.from_inventory({"member": False, "state": "none"}, SERVICES)
        self.assertEqual((stored["state"], stored["source"]), ("unknown", "services"))
        self.assertTrue(cluster_guard.blocks(stored))

    def test_old_agent_without_the_field(self):
        # no cluster field: not a cluster node ...
        self.assertIsNone(cluster_guard.from_inventory(None, {"services": [{"name": "Spooler", "state": "Running"}]}))
        self.assertIsNone(cluster_guard.from_inventory(None, SERVICES_STOPPED))
        # ... unless ClusSvc runs: unknown -> refused
        stored = cluster_guard.from_inventory(None, SERVICES)
        self.assertEqual(stored["state"], "unknown")
        self.assertIn("ClusSvc", stored["error"])
        self.assertTrue(cluster_guard.blocks(stored))
        # services as a plain list (older data) and as JSON text
        self.assertTrue(cluster_guard.service_running([{"name": "clussvc", "state": "running"}]))
        self.assertTrue(cluster_guard.service_running(json.dumps(SERVICES)))
        self.assertFalse(cluster_guard.service_running("not json"))

    def test_normalize_bounds_and_cleans(self):
        stored = cluster_guard.normalize({
            "member": True, "state": "member", "name": "C\x07LU" + "x" * 500, "s2d": "yes",
            "nodes": ["A", "a", 5, None] + [f"N{i}" for i in range(100)], "error": "e" * 1000})
        self.assertTrue(stored["name"].startswith("C LU"))
        self.assertEqual(len(stored["name"]), cluster_guard.MAX_NAME)
        self.assertEqual(stored["nodes"][0], "A")
        self.assertNotIn("a", stored["nodes"])
        self.assertEqual(len(stored["nodes"]), cluster_guard.MAX_NODES)
        self.assertIsNone(stored["s2d"])  # not a boolean
        self.assertEqual(len(stored["error"]), cluster_guard.MAX_ERROR)
        # an unknown state: unknown when the agent says member, else none
        self.assertEqual(cluster_guard.normalize({"member": True, "state": "weird"})["state"], "unknown")
        self.assertEqual(cluster_guard.normalize({"state": "weird"})["state"], "none")
        self.assertIsNone(cluster_guard.normalize("member"))

    def test_blocks_reads_json_text(self):
        self.assertTrue(cluster_guard.blocks(json.dumps(S2D)))
        self.assertFalse(cluster_guard.blocks(None))
        self.assertFalse(cluster_guard.blocks("{broken"))

    def test_install_note(self):
        self.assertIn("(CLU-S2D)", cluster_guard.install_note(S2D))
        self.assertIn("no reboot", cluster_guard.install_note(None))


class RebootRequestTests(unittest.TestCase):
    ROW = {"removal_state": None, "os_family": "windows", "cluster": None}

    def test_cluster_node_is_skipped(self):
        self.assertIsNone(node_reboot.blocker(self.ROW))
        row = {**self.ROW, "cluster": cluster_guard.view(S2D)}
        self.assertEqual(node_reboot.blocker(row), "cluster_node")
        # a cancel only withdraws: it still goes out
        self.assertIsNone(node_reboot.blocker(row, cancel=True))
        # removal and OS come first (no job either way)
        self.assertEqual(node_reboot.blocker({**row, "removal_state": "removed"}), "removal")


class ReportTests(unittest.TestCase):
    def test_blocked_cluster_report(self):
        refusal = ("Restart refused: this machine is a node of failover cluster CLU-S2D (S2D: yes); "
                   "Octofleet does not restart cluster nodes")
        report = dn.parse_report({"state": "blocked_cluster", "reason": refusal, "job_id": None})
        self.assertEqual(report["state"], "blocked_cluster")
        self.assertEqual(report["error"], refusal[:200])
        self.assertIsNone(report["restart_at"])
        self.assertEqual(dn.parse_report({"state": "blocked_cluster"})["error"], "restart refused: failover cluster node")
        with self.assertRaises(ValueError):
            dn.parse_report({"state": "blocked_cluster", "error": "x"})

    def test_blocked_report_ends_the_shown_restart(self):
        job = {"id": "j1", "status": "success", "queued_at": (NOW - timedelta(minutes=5)).isoformat(),
               "completed_at": (NOW - timedelta(minutes=4)).isoformat(),
               "payload": {"action": "reboot", "at": (NOW + timedelta(minutes=30)).isoformat()}}
        self.assertEqual(node_reboot.reboot_state(job, None, NOW)["state"], "restarting")
        blocked = {"state": "blocked_cluster", "job_id": "j1", "updated_at": (NOW - timedelta(minutes=4)).isoformat()}
        self.assertIsNone(node_reboot.reboot_state(job, None, NOW, blocked))


class InstallationTests(unittest.TestCase):
    def test_installation_restart_is_held(self):
        restarting = {"state": "restarting", "job_id": "j2", "restart_at": NOW.isoformat()}
        held = cluster_guard.hold_installation(restarting, S2D)
        self.assertEqual(held, {"state": "awaiting_restart", "job_id": "j2", "restart_blocked": "cluster_node"})
        self.assertIs(cluster_guard.hold_installation(restarting, None), restarting)
        installing = {"state": "installing", "job_id": "j2"}
        self.assertIs(cluster_guard.hold_installation(installing, S2D), installing)
        self.assertIsNone(cluster_guard.hold_installation(None, S2D))


if __name__ == "__main__":
    unittest.main()
