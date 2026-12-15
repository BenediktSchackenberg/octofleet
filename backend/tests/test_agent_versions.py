"""Agent version order, on the server and in the agents.

Windows: a release is X.Y.Z (its tag); a local build is X.Y.Z.N, N commits after release X.Y.Z. It sorts
above that release and below the next one, so agents take a local build, and later the next release by
themselves: 0.10.0 < 0.10.0.1 < 0.10.0.12 < 0.10.1.

Linux: a release is X.Y.Z-linux; a build that is not a release is X.Y.Z-linux.local.N. The Linux agent
compares with `sort -V` (check_for_update); the server's order must be the same:
0.5.6-linux < 0.5.6-linux.local.1 < 0.5.6-linux.local.12 < 0.5.7-linux.
"""
import shutil
import subprocess
import unittest

import agent_mirror
from agent_outdated import Latest, agent_update, parse
from remote_capabilities import is_linux_agent
from routers.agent_releases import version_key, version_text


def _sort_v_works() -> bool:
    """True if `sort -V` is the version sort the Linux agent uses. shutil.which("sort") is not enough: Windows has its
    own sort.exe, which has no -V and fails."""
    if not shutil.which("sort"):
        return False
    try:
        result = subprocess.run(["sort", "-V"], input="1.10\n1.9\n", capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and result.stdout.split() == ["1.9", "1.10"]


WINDOWS = ["0.9.9", "0.9.76", "0.10.0", "0.10.0.1", "0.10.0.2", "0.10.0.12", "0.10.1", "0.11.0", "1.0.0"]
LINUX = ["0.5.5-linux", "0.5.6-linux", "0.5.6-linux.local.1", "0.5.6-linux.local.2", "0.5.6-linux.local.12",
         "0.5.7-linux", "0.5.10-linux", "0.5.57-linux", "0.6.0-linux"]


def ascending(key, versions):
    keys = [key(v) for v in versions]
    return all(a is not None and b is not None and a < b for a, b in zip(keys, keys[1:]))


class WindowsOrderTests(unittest.TestCase):
    def test_release_file_versions(self):
        self.assertTrue(ascending(version_key, WINDOWS))
        self.assertEqual(version_key("0.10.0"), (0, 10, 0, 0))
        self.assertEqual(version_key("0.10.0.12"), (0, 10, 0, 12))
        for bad in ("0.10", "0.10.0.0", "0.10.0.1.2", "v0.10.0", "0.10.0-linux", "", None):
            self.assertIsNone(version_key(bad), bad)
        self.assertEqual([version_text(version_key(v)) for v in WINDOWS], WINDOWS)

    def test_node_versions(self):
        self.assertTrue(ascending(parse, WINDOWS))
        self.assertEqual(parse("0.10.0.0"), parse("0.10.0"))  # a release's assembly version
        self.assertEqual(parse("v0.10.0.4"), parse("0.10.0.4"))

    def test_mirror_takes_releases_only(self):
        self.assertEqual(agent_mirror.parse_version("v0.10.1"), version_key("0.10.1"))
        self.assertIsNone(agent_mirror.parse_version("v0.10.0.4"))
        self.assertLess(version_key("0.10.0.4"), agent_mirror.parse_version("v0.10.1"))
        self.assertGreater(version_key("0.10.0.4"), agent_mirror.parse_version("v0.10.0"))

    def test_outdated(self):
        local = Latest(zip="0.10.0.4")
        self.assertTrue(agent_update(local, "Windows Server 2025", "0.10.0", "script")["outdated"])
        self.assertFalse(agent_update(local, "Windows Server 2025", "0.10.0.4", "script")["outdated"])
        self.assertFalse(agent_update(local, "Windows Server 2025", "0.10.0.12", "script")["outdated"])
        self.assertTrue(agent_update(Latest(zip="0.10.1"), "Windows Server 2025", "0.10.0.12", "script")["outdated"])


class LinuxOrderTests(unittest.TestCase):
    def test_node_versions(self):
        self.assertTrue(ascending(parse, LINUX))
        for bad in ("0.5.6-linux.local.", "0.5.6-linux.local.x", "0.5.6.1-linux.local.1", "0.5.6-linux.dev.1"):
            self.assertIsNone(parse(bad), bad)

    def test_outdated(self):
        self.assertTrue(agent_update(Latest(linux="0.5.6-linux.local.2"), "Debian GNU/Linux 13", "0.5.6-linux.local.1",
                                     None)["outdated"])
        self.assertFalse(agent_update(Latest(linux="0.5.6-linux.local.2"), "Debian GNU/Linux 13", "0.5.6-linux.local.12",
                                      None)["outdated"])
        update = agent_update(Latest(linux="0.5.7-linux"), "Debian GNU/Linux 13", "0.5.6-linux.local.12", None)
        self.assertEqual((update["outdated"], update["package"]), (True, "linux"))

    def test_local_version_is_a_linux_agent(self):
        self.assertTrue(is_linux_agent(None, "0.5.6-linux.local.3"))
        self.assertTrue(is_linux_agent(None, "0.5.6-linux"))
        self.assertFalse(is_linux_agent(None, "0.10.0.3"))

    @unittest.skipUnless(_sort_v_works(), "no sort with -V (GNU coreutils), e.g. the sort.exe of Windows")
    def test_same_order_as_sort_v(self):
        # the agent's own comparison, on the same list shuffled
        shuffled = LINUX[::-1][::2] + LINUX[::-1][1::2]
        result = subprocess.run(["sort", "-V"], input="\n".join(shuffled) + "\n", capture_output=True, text=True,
                                check=True)
        self.assertEqual(result.stdout.split(), LINUX)
        self.assertEqual(sorted(shuffled, key=parse), LINUX)


if __name__ == "__main__":
    unittest.main()
