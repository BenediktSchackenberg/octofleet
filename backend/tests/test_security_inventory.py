"""The security section of the agent's inventory is stored and returned for the node's Security tab."""
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from auth import CurrentUser, get_current_user
from dependencies import get_db
from main import app
from routers.inventory import store_security

# as the Windows agent sends it (SecurityCollector, camelCase)
AGENT_SECURITY = {
    "antivirus": {"products": [], "windowsDefender": {"available": True, "realTimeProtectionEnabled": True,
                                                      "antivirusEnabled": True, "signatureVersion": "1.2.3"}},
    "firewall": {"profiles": [{"name": "Domain", "enabled": True}, {"name": "Public", "enabled": False}]},
    "bitlocker": {"available": False, "reason": "BitLocker is not installed", "volumes": []},
    "tpm": {"present": False, "ready": False},
    "uac": {"enabled": True, "consentPromptBehavior": 5},
    "secureBoot": {"supported": True, "enabled": True, "certificates": {
        "kek2023": False, "windowsUefiCa2023": False, "uefiCa2023Status": "NotStarted",
        "certificates": [{"store": "KEK", "name": "Microsoft Corporation KEK CA 2011",
                          "owner": "77fa9abd-0359-4d32-bd60-28f4e78f784b", "notAfter": "2026-06-24"}]}},
    "localAdmins": {"count": 1, "members": [{"name": "Administrator", "isBuiltIn": True}]},
    "deviceGuard": {"available": True, "codeIntegrityPolicyEnforcementStatus": 2,
                    "usermodeCodeIntegrityPolicyEnforcementStatus": 1, "virtualizationBasedSecurityStatus": 2,
                    "securityServicesConfigured": [2], "securityServicesRunning": [2]},
    "appControl": {"policySource": "files", "policies": [{"policyId": "{0283AC0F-FFF1-49AE-ADA1-8A933130CAD6}"}],
                   "vulnerableDriverBlocklistEnable": 1},
    "appLocker": {"available": True, "collections": [], "appIdSvcStatus": "Stopped"},
}

# as the Linux agent sends it (collect_security in linux-agent/agent.sh)
LINUX_SECURITY = {
    "loginUsers": ["root", "admin"],
    "sudoUsers": ["admin"],
    "ssh": {"port": "22", "permitRootLogin": "prohibit-password", "passwordAuthentication": "yes"},
    "firewall": {"type": "ufw", "status": "inactive"},
    "mandatoryAccessControl": "apparmor:enabled",
}


def _pool(conn):
    pool = MagicMock()
    pool.acquire.return_value.__aenter__.return_value = conn
    return pool


class StoreSecurityTests(unittest.IsolatedAsyncioTestCase):
    async def test_agent_sections_go_to_their_columns(self):
        conn = AsyncMock()
        node_uuid = uuid4()
        with patch("routers.inventory.upsert_node", AsyncMock(return_value=node_uuid)):
            await store_security(_pool(conn), "HOST", "HOST", AGENT_SECURITY)
        args = conn.execute.call_args.args
        self.assertIn("INSERT INTO security_current", args[0])
        (uuid, antivirus, defender, firewall, tpm, uac, uac_enabled, bitlocker, secure_boot, local_admins, linux,
         app_control, applocker, vbs, audit, secure_boot_certs, laps, update_client) = args[1:]
        self.assertEqual(uuid, node_uuid)
        self.assertEqual(json.loads(defender)["signatureVersion"], "1.2.3")
        self.assertEqual(json.loads(antivirus)["products"], [])
        self.assertEqual(json.loads(firewall)["profiles"][1], {"name": "Public", "enabled": False})
        self.assertEqual((uac_enabled, secure_boot), (True, True))
        self.assertEqual(json.loads(local_admins)["count"], 1)
        self.assertIsNone(linux)
        self.assertEqual((json.loads(app_control)["kernelMode"], json.loads(app_control)["userMode"]), ("enforced", "audit"))
        self.assertEqual(json.loads(applocker)["appIdSvc"], "stopped")
        self.assertEqual(json.loads(vbs)["services"]["hvci"], "running")
        self.assertEqual(json.loads(secure_boot_certs)["certificates"][0]["name"], "Microsoft Corporation KEK CA 2011")
        self.assertIsNone(laps)  # an agent that does not report LAPS
        self.assertIsNone(update_client)  # nor the Windows Update client (before 0.9.50)

    async def test_update_client_is_stored_normalised(self):
        conn = AsyncMock()
        sec = {**AGENT_SECURITY, "updateClient": {"policies": [{"key": "AU", "name": "NoAutoUpdate", "value": 1, "origin": "localGpo"},
                                                               {"key": "Elsewhere", "name": "X", "value": 1, "origin": "gpo"}]}}
        with patch("routers.inventory.upsert_node", AsyncMock(return_value=uuid4())):
            await store_security(_pool(conn), "HOST", "HOST", sec)
        stored = json.loads(next(c.args[-1] for c in conn.execute.call_args_list if "INTO security_current" in c.args[0]))
        self.assertEqual(stored["policies"], [{"key": "AU", "name": "NoAutoUpdate", "value": 1, "origin": "localGpo"}])

    async def test_linux_section_is_kept_as_sent(self):
        conn = AsyncMock()
        with patch("routers.inventory.upsert_node", AsyncMock(return_value=uuid4())):
            await store_security(_pool(conn), "linux-host", "linux-host", LINUX_SECURITY)
        args = conn.execute.call_args.args
        firewall, tpm, uac_enabled, local_admins, linux = args[4], args[5], args[7], args[10], args[11]
        self.assertEqual(json.loads(linux), LINUX_SECURITY)
        self.assertEqual(json.loads(firewall), {"type": "ufw", "status": "inactive"})
        self.assertEqual((tpm, uac_enabled, local_admins), (None, None, None))
        self.assertEqual(args[12:], (None, None, None, None, None, None, None))  # no App Control, AppLocker, VBS, audit, Secure Boot certificates, LAPS, update client


class GetSecurityTests(unittest.TestCase):
    def tearDown(self):
        app.dependency_overrides.clear()

    def test_returns_what_the_agent_sent(self):
        node_uuid = uuid4()
        conn = AsyncMock()
        conn.fetchrow.side_effect = [
            {"id": node_uuid},
            {"antivirus": json.dumps(AGENT_SECURITY["antivirus"]),
             "defender": json.dumps(AGENT_SECURITY["antivirus"]["windowsDefender"]),
             "firewall": json.dumps(AGENT_SECURITY["firewall"]), "tpm": json.dumps(AGENT_SECURITY["tpm"]),
             "uac": json.dumps(AGENT_SECURITY["uac"]), "bitlocker": json.dumps(AGENT_SECURITY["bitlocker"]),
             "secure_boot": True, "local_admins": json.dumps(AGENT_SECURITY["localAdmins"]), "linux": None,
             "app_control": json.dumps({"kernelMode": "enforced"}), "applocker": None, "vbs": None, "audit": None,
             "secure_boot_certs": json.dumps(AGENT_SECURITY["secureBoot"]["certificates"]), "laps": None,
             "updated_at": datetime(2026, 11, 10, tzinfo=timezone.utc)},
        ]
        app.dependency_overrides[get_db] = lambda: _pool(conn)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(str(uuid4()), "viewer", ["inventory:read"])
        client = TestClient(app, raise_server_exceptions=False)  # no "with": startup would connect to the database
        try:
            response = client.get(f"/api/v1/inventory/security/{node_uuid}")
        finally:
            client.close()
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertTrue(data["defender"]["realTimeProtectionEnabled"])
        self.assertEqual(data["antivirusProducts"], [])
        self.assertEqual(data["firewall"]["profiles"][0]["name"], "Domain")
        self.assertEqual(data["uac"]["consentPromptBehavior"], 5)
        self.assertIs(data["secureBoot"], True)
        self.assertEqual(data["secureBootCertificates"]["uefiCa2023Status"], "NotStarted")
        self.assertEqual([i["kind"] for i in data["secureBootIssues"]], ["secureBootCerts2011"])
        self.assertEqual(data["bitlocker"]["reason"], "BitLocker is not installed")
        self.assertEqual(data["appControl"]["kernelMode"], "enforced")
        self.assertIsNone(data["appLocker"])

    def test_returns_the_linux_section(self):
        node_uuid = uuid4()
        conn = AsyncMock()
        conn.fetchrow.side_effect = [
            {"id": node_uuid},
            {"antivirus": json.dumps({}), "defender": None, "firewall": json.dumps(LINUX_SECURITY["firewall"]),
             "tpm": None, "uac": None, "bitlocker": None, "secure_boot": None, "local_admins": None,
             "linux": json.dumps(LINUX_SECURITY), "app_control": None, "applocker": None, "vbs": None, "audit": None, "secure_boot_certs": None, "laps": None,
             "updated_at": None},
        ]
        app.dependency_overrides[get_db] = lambda: _pool(conn)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(str(uuid4()), "viewer", ["inventory:read"])
        client = TestClient(app, raise_server_exceptions=False)
        try:
            response = client.get(f"/api/v1/inventory/security/{node_uuid}")
        finally:
            client.close()
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["linux"]["ssh"]["passwordAuthentication"], "yes")
        self.assertIsNone(data["defender"])


if __name__ == "__main__":
    unittest.main()
