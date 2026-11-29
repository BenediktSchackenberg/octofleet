"""Secure Boot certificate rollout as readiness issues (secure_boot.py), with the values the Windows agent
sends - the "updated" case is what both test servers reported on 2026-11-29."""

import unittest

from secure_boot import ISSUE_TEXTS, secure_boot_issues

UPDATED = {"kek2023": True, "windowsUefiCa2023": True, "microsoftUefiCa2023": False, "pca2011Revoked": True,
           "uefiCa2023Status": "Updated", "windowsUefiCa2023Capable": 2, "availableUpdates": 0,
           "bootManager": {"version": "10.0.28000.352", "issuer": "Microsoft Windows Production PCA 2026 RSA2048-SHA256",
                           "signed2011": False}}


def kinds(issues):
    return [(i["kind"], i["severity"]) for i in issues]


class SecureBootIssueTests(unittest.TestCase):
    def test_fully_updated_has_no_issues(self):
        self.assertEqual(secure_boot_issues(True, UPDATED), [])

    def test_only_2011_certificates(self):
        issues = secure_boot_issues(True, {**UPDATED, "kek2023": False, "windowsUefiCa2023": False,
                                           "uefiCa2023Status": "NotStarted", "bootManager": None})
        self.assertEqual(kinds(issues), [("secureBootCerts2011", "warning")])
        self.assertEqual(issues[0]["missing"], ["Microsoft Corporation KEK 2K CA 2023", "Windows UEFI CA 2023"])
        self.assertEqual(issues[0]["status"], "NotStarted")

    def test_in_progress_and_error(self):
        issues = secure_boot_issues(True, {**UPDATED, "uefiCa2023Status": "InProgress", "uefiCa2023Error": -2147024894})
        self.assertEqual(kinds(issues), [("secureBootUpdatePending", "info"), ("secureBootUpdateError", "warning")])
        self.assertEqual(issues[1]["error"], "0x80070002")  # a negative REG_DWORD as the HRESULT
        self.assertEqual(ISSUE_TEXTS["secureBootUpdatePending"].format(status="InProgress"),
                         "Secure Boot certificate update: InProgress")

    def test_boot_manager_still_2011(self):
        bm_2011 = {"issuer": "Microsoft Windows Production PCA 2011", "signed2011": True}
        issues = secure_boot_issues(True, {**UPDATED, "uefiCa2023Status": "InProgress", "pca2011Revoked": False,
                                           "bootManager": bm_2011})
        self.assertEqual(kinds(issues), [("secureBootUpdatePending", "info"), ("bootManager2011", "warning")])
        # Both test servers: the 2011 PCA is revoked and they boot, so the boot manager that runs is not the
        # 2011 one - the boot\EFI file Windows keeps is
        self.assertEqual(secure_boot_issues(True, {**UPDATED, "bootManager": bm_2011}), [])

    def test_unknown_never_counts_as_missing(self):
        self.assertEqual(secure_boot_issues(True, {"kek2023": None, "windowsUefiCa2023": None, "errors": ["db: access denied"]}), [])
        self.assertEqual(secure_boot_issues(True, None), [])           # older agent: no certificate data
        self.assertEqual(secure_boot_issues(False, {"kek2023": False}), [])  # Secure Boot off: not this rule
        self.assertEqual(secure_boot_issues(None, {"kek2023": False}), [])


if __name__ == "__main__":
    unittest.main()
