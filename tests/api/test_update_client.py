"""The Windows Update client configuration (Updates tab, section *Update client*): stored from the agent's
security section, translated by GET /api/v1/inventory/update-client/{node_id}. All names are invented."""

import os
import uuid

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
MU, WU = "7971f918-a847-4430-9279-4a52d1efe18d", "9482f4b4-e343-43b6-b170-9a65bc822c77"


def _headers():
    return {"X-API-Key": os.environ["INVENTORY_API_KEY"]}, {"Authorization": f"Bearer {os.environ['TEST_ADMIN_TOKEN']}"}


def _push(node_id, security, os_name="Microsoft Windows 10 Pro", os_build="26100.4351"):
    agent, _ = _headers()
    payload = {"hostname": node_id, "nodeId": node_id, "security": security,
               "system": {"os": {"name": os_name, "version": "10.0.26100", "build": os_build}}}
    return requests.post(f"{API_URL}/api/v1/inventory/full", json=payload, headers=agent, timeout=15)


def _get(node_id):
    _, user = _headers()
    return requests.get(f"{API_URL}/api/v1/inventory/update-client/{node_id}", headers=user, timeout=10)


WORKSTATION = {
    "policies": [
        {"key": "AU", "name": "NoAutoUpdate", "value": 1, "origin": "localGpo"},
        {"key": "WindowsUpdate", "name": "DisableWindowsUpdateAccess", "value": 1, "origin": "localGpo"},
        {"key": "WindowsUpdate", "name": "SomethingNew", "value": "x", "origin": "unknown"},
        {"key": "MdmUpdate", "name": "AllowAutoUpdate_ProviderSet", "value": 1, "origin": "mdm"},
    ],
    "services": [
        {"name": "Microsoft Update", "serviceId": MU, "isDefaultAUService": True, "isManaged": False, "isRegisteredWithAU": True, "serviceUrl": ""},
        {"name": "Windows Update", "serviceId": WU, "isDefaultAUService": False, "isManaged": False, "isRegisteredWithAU": False, "serviceUrl": ""},
    ],
    "autoUpdate": {"serviceEnabled": True, "notificationLevel": 1, "lastSearchSuccess": None, "lastInstallSuccess": None},
    "windowsServices": [{"name": "wuauserv", "installed": True, "state": "Stopped", "startType": "Manual"}],
    "rebootPending": False, "configMgrClient": False, "wsusServer": False,
    "groupPolicyObjects": [], "groupPolicyCacheRead": False,
    "osBuild": 26100, "osDisplayVersion": "24H2", "osEdition": "Professional", "errors": [],
}


def test_update_client_round_trip_warnings_first():
    node_id = f"wucfg-{uuid.uuid4().hex}"
    pushed = _push(node_id, {"firewall": {"profiles": []}, "updateClient": WORKSTATION})
    assert pushed.status_code == 200, pushed.text
    assert "security" in pushed.json()["submitted"], pushed.text

    response = _get(node_id)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["available"] is True
    assert [w["id"] for w in data["warnings"]][:2] == ["autoUpdatesOff", "wuAccessDisabled"]
    assert data["warnings"][0]["origins"] == ["localGpo"]
    # one answer for the switch: off by local Group Policy (ServiceEnabled=true does not make it "enabled")
    assert data["state"]["automaticUpdating"] == {"state": "off", "setting": "noAutoUpdate", "value": 1, "origin": "localGpo"}
    assert data["source"]["kind"] == "microsoftUpdate" and data["services"][0]["kind"] == "microsoftUpdate"
    assert data["os"]["name"] == "Windows 11", "named by build, not by the product name"
    by_name = {s["name"]: s for s in data["settings"]}
    assert by_name["NoAutoUpdate"]["id"] == "noAutoUpdate" and by_name["NoAutoUpdate"]["gpo"]["name"] == "Configure Automatic Updates"
    assert by_name["SomethingNew"]["kind"] == "raw", "an unknown value is shown raw"
    assert "AllowAutoUpdate_ProviderSet" not in by_name

    # the node by its UUID as well
    uuid_ = requests.get(f"{API_URL}/api/v1/nodes/{node_id}", headers=_headers()[1], timeout=10)
    if uuid_.status_code == 200 and uuid_.json().get("id"):
        assert _get(uuid_.json()["id"]).json()["data"]["available"] is True

    # a later push without the section (an older agent after a downgrade) clears it: the page asks for the new agent
    assert _push(node_id, {"firewall": {"profiles": []}}).status_code == 200
    assert _get(node_id).json()["data"] == {"available": False, "requiredAgent": "0.9.50"}


def test_old_agents_and_unknown_nodes():
    node_id = f"wucfg-{uuid.uuid4().hex}"
    assert _push(node_id, {"firewall": {"profiles": []}}).status_code == 200
    assert _get(node_id).json()["data"] == {"available": False, "requiredAgent": "0.9.50"}
    # a node without any security inventory
    bare = f"wucfg-{uuid.uuid4().hex}"
    assert requests.post(f"{API_URL}/api/v1/inventory/full", json={"hostname": bare, "nodeId": bare,
                         "system": {"os": {"name": "Microsoft Windows Server 2022 Standard"}}},
                         headers=_headers()[0], timeout=15).status_code == 200
    assert _get(bare).json()["data"]["available"] is False
    assert _get(f"missing-{uuid.uuid4().hex}").status_code == 404


def test_malformed_sections_never_fail_the_push():
    node_id = f"wucfg-{uuid.uuid4().hex}"
    for bad in ("text", [1, 2], {"policies": "x", "services": [None, 3], "autoUpdate": [], "errors": "x",
                                "windowsServices": {"a": 1}, "groupPolicyObjects": None},
                {"policies": [{"key": "AU", "name": "NoAutoUpdate", "value": {"nested": 1}, "origin": 7}]}):
        pushed = _push(node_id, {"firewall": {"profiles": []}, "updateClient": bad})
        assert pushed.status_code == 200, pushed.text
        response = _get(node_id)
        assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["available"] is True and data["settings"][0]["origin"] == "unknown" and data["settings"][0]["value"] is None


def test_requires_a_user_with_inventory_read():
    node_id = f"wucfg-{uuid.uuid4().hex}"
    _push(node_id, {"updateClient": WORKSTATION})
    assert requests.get(f"{API_URL}/api/v1/inventory/update-client/{node_id}", timeout=10).status_code in (401, 403)
