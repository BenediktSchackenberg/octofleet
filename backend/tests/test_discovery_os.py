"""Type and operating system of a discovered device, apart: a Linux VM is type vm, OS linux (the Linux filter was
always empty because "linux" was one of the kinds and a VMware NIC outvoted the SSH banner)."""
import unittest

import discovery_classify as dc


def classify(*items):
    return dc.classify([{"type": t, "value": v} for t, v in items], dc.SHIPPED_RULES if hasattr(dc, "SHIPPED_RULES") else
                       [r for r in dc.SHIPPED])


class OsFamily(unittest.TestCase):
    def test_a_debian_13_vm_is_a_vm_running_linux(self):
        result = classify(("ssh_banner", "SSH-2.0-OpenSSH_10.0p2 Debian-7"), ("mac_prefix", "005056"))
        self.assertEqual((result["kind"], result["type"]), ("vm", "vm"))
        self.assertEqual((result["osFamily"]["family"], result["osFamily"]["confidence"]), ("linux", "medium"))
        self.assertIn("Debian OpenSSH package", result["osFamily"]["evidence"][0]["why"])

    def test_banners_ad_and_names(self):
        cases = [
            ((("ssh_banner", "SSH-2.0-OpenSSH_9.2p1 Debian-2+deb12u3"),), "linux", "high"),
            ((("ssh_banner", "SSH-2.0-OpenSSH_8.9p1 Ubuntu-3ubuntu0.10"),), "linux", "high"),
            ((("ssh_banner", "SSH-2.0-OpenSSH_for_Windows_9.5"),), "windows", "high"),
            ((("ssh_banner", "SSH-2.0-Cisco-1.25"),), "other", "medium"),
            ((("ad_os", "Windows Server 2022 Standard"),), "windows", "high"),
            ((("ad_os", "Red Hat Enterprise Linux"),), "linux", "high"),
            ((("ad_os", "Data ONTAP"),), "other", "medium"),
            ((("name", "srv-debian13-01"),), "linux", "low"),
            ((("ptr", "wks-042.example.com"),), "windows", "low"),
            ((("ttl", "64"),), "linux", "low"),
            ((("ttl", "128"),), "windows", "low"),
            ((("ssh_banner", "SSH-2.0-OpenSSH_9.6"),), "unknown", "low"),  # no distribution named: not known
        ]
        for items, family, level in cases:
            with self.subTest(items=items):
                got = classify(*items)["osFamily"]
                self.assertEqual((got["family"], got["confidence"]), (family, level))

    def test_contradicting_hints_lower_the_confidence(self):
        got = classify(("name", "win-07"), ("ttl", "64"))["osFamily"]
        self.assertEqual(got["confidence"], "low")
        got = classify(("ad_os", "Windows 11 Pro"), ("ptr", "lnx-07.example.com"))["osFamily"]
        self.assertEqual((got["family"], got["confidence"]), ("windows", "high"))  # a name hint does not outweigh AD

    def test_type_of(self):
        self.assertEqual(classify(("ad_os", "Windows Server 2019"))["type"], "server")
        self.assertEqual(classify(("ad_os", "Windows 11 Pro"))["type"], "pc")
        self.assertEqual(classify(("ssh_banner", "SSH-2.0-OpenSSH_9.2p1 Debian-2+deb12u3"))["type"], "server")
        self.assertEqual(classify()["type"], "unknown")
        for kind in dc.KINDS:
            self.assertIn(dc.type_of(kind, None, []), dc.TYPES)

    def test_evidence_has_names_and_ttl(self):
        items = dc.evidence_of([{"source": "manual", "hostname": "SRV-01", "fqdn": "srv-01.example.com",
                                 "details": {"ttl": 64}}])
        self.assertIn({"type": "name", "value": "srv-01"}, items)
        self.assertIn({"type": "ttl", "value": "64"}, items)
