"""The backend's log command (R6-10): never a placeholder - the container name, else the container id, else the
systemd unit, else the process's standard output."""
import os
import unittest
from pathlib import Path
from unittest import mock

import log_command


def exists(*paths):
    return lambda self: str(self) in paths


class LogCommand(unittest.TestCase):
    def run_with(self, env, files=(), cgroup=None):
        read = (lambda self: cgroup) if cgroup is not None else (lambda self: (_ for _ in ()).throw(OSError()))
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(Path, "exists", exists(*files)), \
                mock.patch.object(Path, "read_text", read):
            return log_command.logs_command("job=00000000-0000-0000-0000-000000000001")

    def test_the_configured_container_name(self):
        self.assertEqual(self.run_with({"OCTOFLEET_CONTAINER_NAME": "octofleet-inventory-api", "HOSTNAME": "3f2a9c1d7e4b"},
                                       ["/.dockerenv"]),
                         "docker logs octofleet-inventory-api 2>&1 | grep job=00000000-0000-0000-0000-000000000001")

    def test_in_a_container_without_the_name_its_id(self):
        self.assertEqual(self.run_with({"HOSTNAME": "3f2a9c1d7e4b"}, ["/.dockerenv"]),
                         "docker logs 3f2a9c1d7e4b 2>&1 | grep job=00000000-0000-0000-0000-000000000001")
        self.assertTrue(self.run_with({"HOSTNAME": "3f2a9c1d7e4b"}, ["/run/.containerenv"]).startswith("docker logs 3f2a9c1d7e4b"))

    def test_a_systemd_service_its_unit(self):
        cgroup = "0::/system.slice/octofleet-backend.service\n"
        self.assertEqual(self.run_with({"INVOCATION_ID": "abc", "HOSTNAME": "srv-01"}, cgroup=cgroup),
                         "journalctl -u octofleet-backend.service --no-pager | grep job=00000000-0000-0000-0000-000000000001")

    def test_started_by_hand_its_output(self):
        text = self.run_with({"HOSTNAME": "srv-01"})
        self.assertIn(f"pid {os.getpid()}", text)
        self.assertNotIn("docker", text)

    def test_never_a_placeholder(self):
        for env, files in (({"OCTOFLEET_CONTAINER_NAME": "x"}, ()), ({"HOSTNAME": "h"}, ["/.dockerenv"]), ({}, ())):
            self.assertNotRegex(self.run_with(env, files), r"<[^>]+>")
        self.assertEqual(self.run_with({"OCTOFLEET_CONTAINER_NAME": "name; rm -rf /"}),
                         "docker logs 'name; rm -rf /' 2>&1 | grep job=00000000-0000-0000-0000-000000000001")  # quoted


if __name__ == "__main__":
    unittest.main()
