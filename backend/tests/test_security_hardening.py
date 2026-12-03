"""App Control for Business (WDAC), AppLocker and VBS from the Windows agent's security section, normalised."""
import unittest

from security_hardening import app_control, applocker, audit, laps, vbs

DEVICE_GUARD = {"available": True, "codeIntegrityPolicyEnforcementStatus": 2,
                "usermodeCodeIntegrityPolicyEnforcementStatus": 0, "virtualizationBasedSecurityStatus": 2,
                "securityServicesConfigured": [1, 2], "securityServicesRunning": [2]}


class AppControlTests(unittest.TestCase):
    def test_enforcement_per_mode(self):
        for status, state in ((0, "off"), (1, "audit"), (2, "enforced"), (7, "unknown"), (None, "unknown")):
            sec = {"deviceGuard": {**DEVICE_GUARD, "usermodeCodeIntegrityPolicyEnforcementStatus": status}}
            self.assertEqual(app_control(sec)["userMode"], state, status)
        self.assertEqual(app_control({"deviceGuard": DEVICE_GUARD})["kernelMode"], "enforced")

    def test_missing_class_is_unknown(self):
        # older Windows: no DeviceGuard namespace
        result = app_control({"deviceGuard": {"available": False, "error": "Invalid namespace"}, "appControl": {}})
        self.assertEqual((result["kernelMode"], result["userMode"]), ("unknown", "unknown"))
        self.assertEqual(result["vulnerableDriverBlocklist"], "unknown")
        self.assertIsNone(result["policies"])
        self.assertEqual(result["error"], "Invalid namespace")

    def test_audit(self):
        self.assertEqual(audit({"audit": {"processCreation": True, "commandLine": False, "processMonitorSource": "processTrace"}}),
                         {"processCreation": True, "commandLine": False, "processMonitorSource": "processTrace"})
        # unknown stays unknown; an unknown source is dropped
        self.assertEqual(audit({"audit": {"processCreation": None, "commandLine": "yes", "processMonitorSource": "magic"}}),
                         {"processCreation": None, "commandLine": None, "processMonitorSource": None})
        self.assertIsNone(audit({"audit": "garbage"}))

    def test_older_agent_sends_nothing(self):
        self.assertIsNone(audit({"firewall": {}}))
        self.assertIsNone(app_control({"firewall": {}}))
        self.assertIsNone(vbs({"firewall": {}}))
        self.assertIsNone(applocker({"firewall": {}}))

    def test_policies_and_blocklist(self):
        result = app_control({"deviceGuard": DEVICE_GUARD, "appControl": {
            "policySource": "citool", "vulnerableDriverBlocklistEnable": 0, "policies": [
                {"policyId": "d2bda982-ccf6-4344-ac5b-0b44427b6816", "basePolicyId": "D2BDA982-CCF6-4344-AC5B-0B44427B6816",
                 "friendlyName": "Microsoft Windows Driver Policy", "version": "10.0.26100.4",
                 "isSystemPolicy": True, "isSignedPolicy": True, "isEnforced": True},
                {"policyId": "{11111111-0000-0000-0000-000000000000}",
                 "basePolicyId": "{22222222-0000-0000-0000-000000000000}", "friendlyName": "Line of business"},
                {"policyId": "{0283AC0F-FFF1-49AE-ADA1-8A933130CAD6}"},  # from the policy files: id only
                "garbage",
            ]}})
        self.assertEqual(result["vulnerableDriverBlocklist"], "off")
        self.assertEqual(result["policySource"], "citool")
        driver, supplemental, file_only = result["policies"]
        self.assertEqual((driver["name"], driver["signed"], driver["supplemental"]),
                         ("Microsoft Windows Driver Policy", True, False))
        self.assertTrue(supplemental["supplemental"])
        self.assertEqual((file_only["name"], file_only["supplemental"], file_only["enforced"]), (None, None, None))

    def test_blocklist_on(self):
        result = app_control({"deviceGuard": DEVICE_GUARD, "appControl": {"vulnerableDriverBlocklistEnable": 1}})
        self.assertEqual(result["vulnerableDriverBlocklist"], "on")


class VbsTests(unittest.TestCase):
    def test_services(self):
        result = vbs({"deviceGuard": DEVICE_GUARD})
        self.assertEqual(result["status"], "running")
        self.assertEqual(result["services"], {"credentialGuard": "notRunning", "hvci": "running", "systemGuard": "off"})

    def test_status_values(self):
        for status, state in ((0, "off"), (1, "notRunning"), (2, "running"), (None, "unknown")):
            self.assertEqual(vbs({"deviceGuard": {**DEVICE_GUARD, "virtualizationBasedSecurityStatus": status}})["status"], state)

    def test_unavailable_is_unknown(self):
        result = vbs({"deviceGuard": {"available": False, "error": "Access denied"}})
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(set(result["services"].values()), {"unknown"})
        self.assertEqual(result["error"], "Access denied")


class AppLockerTests(unittest.TestCase):
    def test_collections(self):
        result = applocker({"appLocker": {"available": True, "appIdSvcStatus": "Running", "collections": [
            {"type": "Exe", "enforcementMode": "AuditOnly", "ruleCount": 3},
            {"type": "Script", "enforcementMode": "Enabled", "ruleCount": 1},
            {"type": "Msi", "enforcementMode": "NotConfigured", "ruleCount": 2},  # rules without a mode: enforced
            {"type": "Dll", "enforcementMode": "Enabled", "ruleCount": 0},  # no rules: nothing is restricted
        ]}})
        states = {c["type"]: (c["state"], c["ruleCount"]) for c in result["collections"]}
        self.assertEqual(states, {"exe": ("audit", 3), "msi": ("enforced", 2), "script": ("enforced", 1),
                                  "dll": ("off", 0), "appx": ("off", 0)})
        self.assertEqual(result["appIdSvc"], "running")

    def test_not_available(self):
        result = applocker({"appLocker": {"available": False, "error": "Get-AppLockerPolicy is not recognized",
                                          "appIdSvcStatus": None}})
        self.assertEqual({c["state"] for c in result["collections"]}, {"unknown"})
        self.assertEqual(result["appIdSvc"], "unknown")
        self.assertEqual(result["error"], "Get-AppLockerPolicy is not recognized")

    def test_unexpected_values_do_not_raise(self):
        result = applocker({"appLocker": {"available": True, "collections": [{"type": "Exe", "ruleCount": "x"}, 5]}})
        self.assertEqual(result["collections"][0]["state"], "off")


class LapsTests(unittest.TestCase):
    def test_windows_laps_active_directory_kept_with_its_settings(self):
        info = laps({"laps": {"state": "windowsLapsAd", "policySource": "gpo", "backupDirectory": 2, "passwordAgeDays": 30,
                              "passwordComplexity": 4, "adPasswordEncryptionEnabled": True, "administratorAccountName": None,
                              "legacyPolicy": True, "legacyIgnored": True, "legacyCseInstalled": False}})
        self.assertEqual((info["state"], info["policySource"], info["backupDirectory"]), ("windowsLapsAd", "gpo", 2))
        self.assertEqual((info["passwordAgeDays"], info["passwordComplexity"], info["adPasswordEncryptionEnabled"]), (30, 4, True))
        self.assertTrue(info["legacyPolicy"] and info["legacyIgnored"])
        self.assertIsNone(info["administratorAccountName"])

    def test_unknown_values_and_keys_are_dropped(self):
        info = laps({"laps": {"state": "magic", "policySource": "registry", "passwordAgeDays": "30", "passwordLength": True,
                              "adBackupDsrmPassword": 1, "password": "secret", "administratorAccountName": "  "}})
        self.assertEqual(info["state"], "unknown")
        self.assertIsNone(info["policySource"])
        self.assertIsNone(info["passwordAgeDays"])
        self.assertIsNone(info["passwordLength"])
        self.assertIsNone(info["adBackupDsrmPassword"])
        self.assertIsNone(info["administratorAccountName"])
        self.assertNotIn("password", info)

    def test_agents_without_laps(self):
        self.assertIsNone(laps({}))
        self.assertIsNone(laps({"laps": "on"}))

    def test_managed_account_and_last_problem_event_are_kept(self):
        info = laps({"laps": {"state": "windowsLapsAd", "managedAccountName": "Administrator", "managedAccountBuiltIn": True,
                              "managedAccountExists": True, "managedAccountEnabled": False,
                              "lastIssueEventId": 10067, "lastIssueEventTime": "2026-12-03T04:12:30.5+01:00"}})
        self.assertEqual(info["managedAccountName"], "Administrator")
        self.assertEqual((info["managedAccountBuiltIn"], info["managedAccountExists"], info["managedAccountEnabled"]), (True, True, False))
        self.assertEqual(info["lastIssueEventId"], 10067)
        self.assertEqual(info["lastIssueEventTime"], "2026-12-03T03:12:30.500000Z")

    def test_older_agents_and_bad_values_give_no_account_state(self):
        old = laps({"laps": {"state": "windowsLapsAd"}})   # 0.9.55 and older
        for key in ("managedAccountName", "managedAccountBuiltIn", "managedAccountExists", "managedAccountEnabled",
                    "lastIssueEventId", "lastIssueEventTime"):
            self.assertIn(key, old)
            self.assertIsNone(old[key], key)
        bad = laps({"laps": {"state": "windowsLapsAd", "managedAccountEnabled": "no", "managedAccountExists": 0,
                             "lastIssueEventId": True, "lastIssueEventTime": "yesterday"}})
        self.assertIsNone(bad["managedAccountEnabled"])
        self.assertIsNone(bad["managedAccountExists"])
        self.assertIsNone(bad["lastIssueEventId"])
        self.assertIsNone(laps({"laps": {"lastIssueEventId": 4624, "lastIssueEventTime": "2026-12-03T04:00:00Z"}})["lastIssueEventId"])
        no_time = laps({"laps": {"lastIssueEventId": 10013, "lastIssueEventTime": "yesterday"}})
        self.assertEqual((no_time["lastIssueEventId"], no_time["lastIssueEventTime"]), (10013, None))


if __name__ == "__main__":
    unittest.main()
