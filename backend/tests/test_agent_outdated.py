"""Whether a node's agent is behind what this server serves (agent_outdated.py, the Admin -> Agents list).

Windows agents compare with the package they update from: MSI agents with the newest MSI, script installs
with the newest ZIP; Linux agents with agent.sh. An MSI agent with no newer MSI on the server but a newer
ZIP or GitHub release is outdated with reason "no_newer_msi" (its self-update cannot move it).
"""
import time
import unittest

import agent_outdated
from agent_monitor import AgentMonitor
from agent_outdated import Latest, agent_update

LATEST = Latest(zip="0.9.69", msi="0.9.8", linux="0.5.5-linux", zip_since="2026-12-08T10:00:00+00:00",
                msi_since="2026-12-07T10:00:00+00:00")


class OutdatedTests(unittest.TestCase):
    def test_msi_agent_compares_with_the_msi(self):
        update = agent_update(LATEST, "Microsoft Windows Server 2025 Standard", "0.9.6", "msi")
        self.assertEqual((update["outdated"], update["latest"], update["package"], update["reason"]),
                         (True, "0.9.8", "msi", None))
        self.assertEqual(update["since"], LATEST.msi_since)

    def test_script_agent_compares_with_the_zip(self):
        update = agent_update(LATEST, "Microsoft Windows 11 Pro", "0.9.68", "script")
        self.assertEqual((update["outdated"], update["latest"], update["package"]), (True, "0.9.69", "zip"))
        self.assertFalse(agent_update(LATEST, "Microsoft Windows 11 Pro", "0.9.69", "script")["outdated"])
        # no installation report (older agents): the ZIP
        self.assertEqual(agent_update(LATEST, "Microsoft Windows 11 Pro", "0.9.8", None)["package"], "zip")

    def test_msi_agent_without_a_newer_msi(self):
        update = agent_update(LATEST, "Microsoft Windows 11 Pro", "0.9.8", "msi")
        self.assertEqual((update["outdated"], update["latest"], update["reason"]), (True, "0.9.69", "no_newer_msi"))
        # the incident: the server holds only the MSI it has, GitHub has a newer release
        stale = Latest(msi="0.9.6", github="0.9.8")
        update = agent_update(stale, "Microsoft Windows Server 2025 Standard", "0.9.6", "msi")
        self.assertEqual((update["outdated"], update["latest"], update["reason"]), (True, "0.9.8", "no_newer_msi"))
        self.assertFalse(agent_update(Latest(msi="0.9.8", github="0.9.8"), "Windows", "0.9.8", "msi")["outdated"])

    def test_linux_agent_compares_with_agent_sh(self):
        self.assertFalse(agent_update(LATEST, "Debian GNU/Linux 13", "0.5.5-linux", None)["outdated"])
        update = agent_update(LATEST, "Debian GNU/Linux 13", "0.5.4-linux", None)
        self.assertEqual((update["outdated"], update["latest"], update["package"]), (True, "0.5.5-linux", "linux"))
        # the Windows ZIP is never the target of a Linux agent
        self.assertFalse(agent_update(Latest(zip="9.9.9", linux="0.5.5-linux"), "Ubuntu 24.04", "0.5.5-linux", None)["outdated"])

    def test_versions_compare_numerically(self):
        self.assertTrue(agent_update(Latest(zip="0.9.10"), "Windows", "0.9.9", "script")["outdated"])
        self.assertFalse(agent_update(Latest(zip="0.9.8"), "Windows", "0.9.8.0", "script")["outdated"])
        self.assertFalse(agent_update(Latest(zip="0.9.8"), "Windows", "0.9.69", "script")["outdated"])

    def test_unknown_version_or_nothing_served(self):
        self.assertIsNone(agent_update(LATEST, "Windows", None, "msi"))
        self.assertIsNone(agent_update(LATEST, "Windows", "dev-build", "msi"))
        self.assertFalse(agent_update(Latest(), "Windows", "0.9.6", "script")["outdated"])


class AgentListTests(unittest.TestCase):
    def test_summary_row_marker_and_filter(self):
        monitor = AgentMonitor()
        monitor.directory.load([
            {"id": "a", "node_id": "a", "hostname": "msi-old", "os_name": "Microsoft Windows 11 Pro",
             "agent_version": "0.9.6", "install_method": "msi", "last_seen": None},
            {"id": "b", "node_id": "b", "hostname": "script-new", "os_name": "Microsoft Windows 11 Pro",
             "agent_version": "0.9.69", "install_method": "script", "last_seen": None},
            {"id": "c", "node_id": "c", "hostname": "linux-old", "os_name": "Debian GNU/Linux 13",
             "agent_version": "0.5.1-linux", "install_method": None, "last_seen": None},
        ])
        result = monitor.agents({}, now=time.time(), latest=LATEST)
        self.assertEqual(result["summary"]["outdated"], 2)
        self.assertEqual(result["summary"]["registered"], 3)
        rows = {r["hostname"]: r for r in result["agents"]}
        self.assertEqual((rows["msi-old"]["agent_outdated"], rows["msi-old"]["agent_latest"]), (True, "0.9.8"))
        self.assertEqual((rows["script-new"]["agent_outdated"], rows["script-new"]["agent_latest"]), (False, None))
        self.assertEqual(rows["linux-old"]["agent_latest"], "0.5.5-linux")
        only = monitor.agents({}, status="outdated", now=time.time(), latest=LATEST)
        self.assertEqual(sorted(r["hostname"] for r in only["agents"]), ["linux-old", "msi-old"])
        self.assertEqual(only["summary"]["total"], 3)  # the summary counts all agents

    def test_package_for(self):
        self.assertEqual(agent_outdated.package_for(None, "0.5.5-linux", None), "linux")
        self.assertEqual(agent_outdated.package_for("Microsoft Windows 11", "0.9.8", "msi"), "msi")
        self.assertEqual(agent_outdated.package_for(None, "0.9.8", "unknown"), "zip")


if __name__ == "__main__":
    unittest.main()
