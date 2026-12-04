"""Which nodes can serve screen viewing: the Windows agent can, the Linux agent cannot."""
import unittest

from remote_capabilities import is_linux_agent, screen_supported


class ScreenSupportTests(unittest.TestCase):
    def test_linux_agent_by_version(self):
        for version in ("0.5.47-linux", "0.5.48-LINUX", " 0.5.2-linux "):
            self.assertTrue(is_linux_agent(None, version), version)
            self.assertFalse(screen_supported(None, version), version)

    def test_linux_agent_by_os(self):
        for os_name in ("Ubuntu 22.04.5 LTS", "Debian GNU/Linux 13 (trixie)", "Rocky Linux 9.6", "CachyOS"):
            self.assertFalse(screen_supported(os_name, None), os_name)

    def test_windows_agent(self):
        for os_name, version in (("Microsoft Windows 11 Pro", "0.9.60"), ("Microsoft Windows Server 2022 Standard", None)):
            self.assertTrue(screen_supported(os_name, version), os_name)

    def test_unknown_node_is_not_refused(self):
        # a node that has not reported yet (no OS, no version): the Windows agent is the default, and
        # the agent's own answer decides - never refuse a node only because nothing is known
        for os_name, version in ((None, None), ("", ""), ("  ", None), (None, "0.9.60")):
            self.assertTrue(screen_supported(os_name, version), (os_name, version))

    def test_windows_wins_over_a_linux_like_word(self):
        # negative case: a Windows edition name that happens to contain a Linux-ish word stays Windows
        self.assertTrue(screen_supported("Microsoft Windows 11 Enterprise (Linux subsystem)", "0.9.60"))


if __name__ == "__main__":
    unittest.main()
