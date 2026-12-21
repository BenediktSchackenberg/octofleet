"""Every unattend OOBE block uses only the settings Microsoft documents.

Microsoft-Windows-Shell-Setup | OOBE lists these child settings:
https://learn.microsoft.com/en-us/windows-hardware/customize/desktop/unattend/microsoft-windows-shell-setup-oobe
SkipMachineOOBE and SkipUserOOBE are not among them. Microsoft's guide to automating OOBE warns against
SkipMachineOOBE and names the settings to use instead (the Hide* settings and ProtectYourPC, as generated here):
https://learn.microsoft.com/en-us/windows-hardware/customize/desktop/automate-oobe
"""
import re
import unittest
from pathlib import Path

from routers.provisioning_domain import generate_autounattend

DOCUMENTED = {
    "HideEULAPage", "HideLocalAccountScreen", "HideOEMRegistrationScreen", "HideOnlineAccountScreens",
    "HideWirelessSetupInOOBE", "NetworkLocation", "OEMAppID", "ProtectYourPC", "UnattendEnableRetailDemo",
    "VMModeOptimizations",
}
ROOT = Path(__file__).resolve().parents[2]
SKIP_DIRS = {".git", "node_modules", ".next", "archive"}
OOBE = re.compile(r"<OOBE>(.*?)</OOBE>", re.S)
CHILD = re.compile(r"<([A-Za-z][A-Za-z0-9]*)[\s/>]")


def oobe_children(text: str) -> set[str]:
    return {name for block in OOBE.findall(text) for name in CHILD.findall(block)}


class UnattendOobeTests(unittest.TestCase):
    def test_the_generated_answer_file_uses_only_documented_oobe_settings(self):
        xml = generate_autounattend("windows-test", "operator-password", agent_api_url="https://api.example.test")
        children = oobe_children(xml)
        self.assertTrue(children, "the generated answer file has an OOBE block")
        self.assertEqual(children - DOCUMENTED, set())

    def test_no_file_of_the_repository_uses_an_undocumented_oobe_setting(self):
        found = {}
        for path in ROOT.rglob("*"):
            if not path.is_file() or SKIP_DIRS & set(path.relative_to(ROOT).parts) or path == Path(__file__).resolve():
                continue
            if path.suffix.lower() not in {".xml", ".template", ".py", ".sh", ".ps1", ".ipxe", ".md"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "<OOBE>" not in text:
                continue
            bad = oobe_children(text) - DOCUMENTED
            if bad:
                found[str(path.relative_to(ROOT))] = sorted(bad)
        self.assertEqual(found, {})


if __name__ == "__main__":
    unittest.main()
