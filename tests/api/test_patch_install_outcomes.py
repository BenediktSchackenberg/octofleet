"""Windows update installations: what the agent did per KB is stored and listed for the node
(GET /api/v1/patches/install-outcomes/{node}); the update list keeps Windows Update's update ID; hotfix
installed dates are never stored in the future; installed updates carry the history's title."""
import json
import os
import uuid
from datetime import date, timedelta

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}

RESULT = {
    "installed": ["KB5132999"], "failed": ["KB5133000"], "reboot_required": True, "error": None,
    "note": "KB5130001 replaced by KB5132061; KB890830 already installed (2026-12-01)",
    "outcomes": {
        "KB5130001": {"outcome": "replaced", "replaced_by": "KB5132061", "date": None},
        "KB890830": {"outcome": "already_installed", "replaced_by": None, "date": "2026-12-01T15:29:00Z"},
        "KB5132999": {"outcome": "installed", "replaced_by": None, "date": None},
        "KB5133000": {"outcome": "failed", "replaced_by": None, "date": None},
        "KB5139999": {"outcome": "not_offered", "replaced_by": None, "date": None},
    },
    "details": {"KB5133000": {"result_code": 4, "hresult": "0x800F0823", "source": "history",
                              "hint": "Windows installed a newer servicing stack first; restart the node and install this update again"}},
}


@pytest.fixture
def node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = f"outcome-win-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname, "system": {"os": {"name": "Microsoft Windows 11 Pro"}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return hostname, r.json()["id"]


def run_install(hostname, node_uuid, stdout, success=True):
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "Install updates", "targetType": "device", "targetId": node_uuid,
        "commandType": "patch_install", "commandData": {"kb_ids": ["KB5130001", "KB890830", "KB5132999", "KB5133000", "KB5139999"]}})
    assert r.status_code == 200, r.text
    job_id = r.json()["id"]
    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    job = next(j for j in body.get("jobs", body) if str(j.get("jobId")) == job_id)
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{job['instanceId']}/result", headers=HEADERS, timeout=10,
                      json={"success": success, "exitCode": 0 if success else 1, "stdout": stdout})
    assert r.status_code == 200, r.text
    return job_id, job["instanceId"]


def outcomes(node, **params):
    r = requests.get(f"{API_URL}/api/v1/patches/install-outcomes/{node}", headers=HEADERS, params=params, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def test_outcomes_of_an_installation_are_stored(node):
    hostname, node_uuid = node
    # the real output: the agent's header line, then the result object
    job_id, instance_id = run_install(hostname, node_uuid, "=== MAIN COMMAND ===\n" + json.dumps(RESULT) + "\n", success=False)
    data = outcomes(node_uuid)
    assert data["total"] == 5
    by_kb = {o["kb_id"]: o for o in data["outcomes"]}
    assert by_kb["KB5130001"]["outcome"] == "replaced" and by_kb["KB5130001"]["replaced_by"] == "KB5132061"
    assert by_kb["KB890830"]["outcome"] == "already_installed" and by_kb["KB890830"]["installed_at"].startswith("2026-12-01T15:29")
    assert by_kb["KB5139999"]["outcome"] == "not_offered"
    assert by_kb["KB5133000"]["outcome"] == "failed" and by_kb["KB5133000"]["hresult"] == "0x800F0823"
    assert "servicing stack" in by_kb["KB5133000"]["hint"]
    assert by_kb["KB5132999"]["job_id"] == job_id and by_kb["KB5132999"]["instance_id"] == instance_id
    # by hostname too, and paged
    assert outcomes(hostname)["total"] == 5
    page = outcomes(node_uuid, limit=2, offset=4)
    assert len(page["outcomes"]) == 1 and page["total"] == 5


def test_old_agent_output_gives_installed_outcomes(node):
    hostname, node_uuid = node
    run_install(hostname, node_uuid, '=== MAIN COMMAND ===\n{"installed":["KB5007651"],"failed":[],"reboot_required":false,"error":null}\n')
    data = outcomes(node_uuid)
    assert [(o["kb_id"], o["outcome"]) for o in data["outcomes"]] == [("KB5007651", "installed")]


def test_output_without_result_stores_nothing(node):
    hostname, node_uuid = node
    run_install(hostname, node_uuid, "=== MAIN COMMAND ===\nSetting up something\nReboot required: no\n")
    assert outcomes(node_uuid)["total"] == 0


def test_outcome_list_bounds():
    for params in ({"limit": 0}, {"limit": 201}, {"offset": -1}):
        r = requests.get(f"{API_URL}/api/v1/patches/install-outcomes/any-node", headers=HEADERS, params=params, timeout=10)
        assert r.status_code == 422, (params, r.status_code)
    r = requests.get(f"{API_URL}/api/v1/patches/install-outcomes/no-such-node-{uuid.uuid4().hex[:8]}", headers=HEADERS, timeout=10)
    assert r.status_code == 404


def test_update_id_is_kept_for_the_install_payload(node):
    hostname, node_uuid = node
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=HEADERS, timeout=10, json={
        "node_id": hostname, "scan": {"status": "succeeded", "source": "windows_update"},
        "patches": [{"kb_id": "UPDATE-6f1c2e4a", "title": "Intel - Display - 31.0.101.5186", "category": "driver",
                     "update_id": "6f1c2e4a-1111-4222-8333-944455556666"},
                    {"kb_id": "KB5132061", "title": "2026-11 Cumulative Update (KB5132061)", "update_id": "x'); drop table nodes; --"}]})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/patches/available/{node_uuid}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    by_kb = {u["kb_id"]: u for u in r.json()["updates"]}
    assert by_kb["UPDATE-6f1c2e4a"]["update_id"] == "6f1c2e4a-1111-4222-8333-944455556666"
    assert by_kb["KB5132061"]["update_id"] is None   # not a Windows Update ID: not stored


def test_hotfix_dates_in_the_future_are_not_stored_and_titles_come_from_the_history(node):
    hostname, _ = node
    future = (date.today() + timedelta(days=10)).isoformat()
    r = requests.post(f"{API_URL}/api/v1/inventory/hotfixes", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname,
        "hotfixes": [{"hotfixId": "KB5132061", "description": "Security Update", "installedOn": future},
                     {"hotfixId": "KB5132688", "description": "Security Update", "installedOn": "2026-11-12"}],
        "updateHistory": [{"updateId": "u-cu", "kbId": "KB5132061", "title": "2026-11 Cumulative Update for Windows 11 Version 25H2 (KB5132061)",
                           "installedOn": "2026-11-12T03:10:00Z", "operation": "Installation", "resultCode": "Succeeded"}]})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/inventory/hotfixes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    by_kb = {h["hotfixId"]: h for h in r.json()["data"]["hotfixes"]}
    assert by_kb["KB5132061"]["installedOn"] is None
    assert by_kb["KB5132061"]["title"].startswith("2026-11 Cumulative Update")
    assert by_kb["KB5132688"]["installedOn"].startswith("2026-11-12")
    assert by_kb["KB5132688"]["title"] is None
