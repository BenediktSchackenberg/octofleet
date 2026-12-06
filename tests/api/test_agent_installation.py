"""How the Windows agent was installed (system inventory `agentInstallation`): stored as the agent reports it,
with known values only, and kept when a later report has none (an older agent)."""
import os
import uuid

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}
CODE = "{ACE97BAD-499A-4AEC-9057-CCAC812CE31E}"


def _push(host, installation=None):
    system = {"os": {"name": "Microsoft Windows 11 Pro", "agentVersion": "0.9.54"}}
    if installation is not None:
        system["agentInstallation"] = installation
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": host, "nodeId": host, "system": system})
    assert r.status_code == 200, r.text


def _installation(host):
    r = requests.get(f"{API_URL}/api/v1/inventory/system/{host}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["data"]["agentInstallation"]


def test_stored_normalized_and_kept():
    host = f"install-method-{uuid.uuid4().hex[:8]}"
    _push(host, {"method": "msi", "productCode": CODE, "msiVersion": "0.9.4",
                 "deployedBy": [{"kind": "gpoSoftwareInstallation", "name": "Agent", "gpo": "Agents - workstations", "comesBack": True},
                                {"kind": "bogus", "name": "dropped"}],
                 "evidence": ["Windows Installer has the agent MSI"], "errors": []})
    got = _installation(host)
    assert got["method"] == "msi" and got["productCode"] == CODE and got["msiVersion"] == "0.9.4"
    assert [d["kind"] for d in got["deployedBy"]] == ["gpoSoftwareInstallation"] and got["deployedBy"][0]["comesBack"] is True
    # an older agent's report without it keeps the last known answer
    _push(host)
    assert _installation(host)["productCode"] == CODE
    # a new answer replaces it
    _push(host, {"method": "script", "deployedBy": [], "evidence": [], "errors": []})
    assert _installation(host) == {"method": "script", "productCode": None, "msiVersion": None, "deployedBy": [], "evidence": [],
                                   "errors": [], "selfUpdate": None}


def test_self_update_stored_with_known_values_only():
    """The agent's self-update (agent: MsiSelfUpdate.Report): mode, why it is off, the last MSI upgrade."""
    host = f"install-method-{uuid.uuid4().hex[:8]}"
    _push(host, {"method": "msi", "productCode": CODE, "msiVersion": "0.9.100", "deployedBy": [], "evidence": [], "errors": [],
                 "selfUpdate": {"mode": "msi", "version": "0.9.101", "result": "failed", "at": "2026-12-06T12:31:00Z",
                                "message": "Error 1920. Service 'Octofleet Node Agent' failed to start." + "x" * 400}})
    su = _installation(host)["selfUpdate"]
    assert su["mode"] == "msi" and su["version"] == "0.9.101" and su["result"] == "failed" and su["offReason"] is None
    assert su["at"] == "2026-12-06T12:31:00+00:00"
    assert su["message"].startswith("Error 1920.") and len(su["message"]) == 256
    # unknown values are dropped, an unknown mode drops the whole entry
    _push(host, {"method": "msi", "deployedBy": [], "evidence": [], "errors": [],
                 "selfUpdate": {"mode": "off", "offReason": "deployed by intune", "version": "1.0; drop", "result": "maybe", "at": "yesterday"}})
    assert _installation(host)["selfUpdate"] == {"mode": "off", "offReason": "deployed by intune", "version": None, "result": None,
                                                 "at": None, "message": None}
    _push(host, {"method": "msi", "deployedBy": [], "evidence": [], "errors": [], "selfUpdate": {"mode": "always"}})
    assert _installation(host)["selfUpdate"] is None


def test_a_node_without_a_report_has_none():
    host = f"install-method-{uuid.uuid4().hex[:8]}"
    _push(host)
    assert _installation(host) is None
