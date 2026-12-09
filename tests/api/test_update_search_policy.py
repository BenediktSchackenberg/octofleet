"""Windows update search policies: the agent reports which client policies its search applied (drivers
excluded and by which policy, Microsoft Update online blocked, no search at all); the server stores them
with the scan, the Update client view shows them, and a search that excludes drivers replaces the node's
list, so driver rows of an earlier search disappear."""
import os
import random
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}

HEX = f"{random.randint(0, 0xFFFFFFFF):08x}"
DRIVER = f"UPDATE-{HEX}"
KB_CU = f"KB58{random.randint(10000, 99999)}"
CU = {"kb_id": KB_CU, "title": f"2026-12 Cumulative Update ({KB_CU})", "category": "security", "severity": "Critical"}
DRV = {"kb_id": DRIVER, "title": "Intel - Net - 23.100.0.4", "category": "driver", "update_id": f"{HEX}-1111-4222-8333-944455556666"}
EXCLUDING = {"drivers_excluded": True, "online_blocked": True, "blocked": False, "drivers_excluded_by": [
    {"policy": "excludeWuDriversInQualityUpdate", "origin": "gpo"},
    {"policy": "dontSearchWindowsUpdate", "origin": "gpo"},
    {"policy": "madeUp", "origin": "gpo"},  # unknown policies are dropped
]}


def _scan(hostname, patches, status="succeeded", policy=None, error=None):
    scan = {"status": status, "source": "wsus", "server": "https://wsus.example.test:8531"}
    if policy is not None:
        scan["policy"] = policy
    if error:
        scan["error"] = error
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=HEADERS, timeout=10,
                      json={"node_id": hostname, "scan": scan, "patches": patches})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = f"wupolicy-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname, "system": {"os": {"name": "Microsoft Windows 11 Pro"}}})
    assert r.status_code == 200, r.text
    return hostname


def _available(hostname):
    r = requests.get(f"{API_URL}/api/v1/patches/available/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return {u["kb_id"]: u for u in r.json()["updates"]}


def _status(hostname):
    r = requests.get(f"{API_URL}/api/v1/patches/scan-status/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_policy_is_stored_with_the_scan_and_shown(node):
    _scan(node, [CU], policy=EXCLUDING)
    policy = {k: v for k, v in _status(node)["policy"].items() if k not in ("setting", "drivers_this_time")}  # the agent's part
    assert policy == {"drivers_excluded": True, "online_blocked": True, "blocked": False, "policy_overridden": False, "drivers_excluded_by": [
        {"policy": "excludeWuDriversInQualityUpdate", "origin": "gpo"},
        {"policy": "dontSearchWindowsUpdate", "origin": "gpo"}]}
    r = requests.get(f"{API_URL}/api/v1/inventory/update-client/{node}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    shown = r.json()["data"]["searchPolicy"]
    assert shown["drivers_excluded"] and shown["online_blocked"] and shown["scannedAt"]
    assert [e["policy"] for e in shown["drivers_excluded_by"]] == ["excludeWuDriversInQualityUpdate", "dontSearchWindowsUpdate"]


def test_driver_rows_disappear_with_an_excluding_scan(node):
    """Guard: a scan replaces the node's list - the drivers of the earlier search do not stay"""
    _scan(node, [CU, DRV])
    assert set(_available(node)) == {KB_CU, DRIVER}
    _scan(node, [CU], policy=EXCLUDING)
    assert set(_available(node)) == {KB_CU}


def test_blocked_search_keeps_the_list_and_says_why(node):
    """No WSUS and access to Windows Update turned off: the agent does not search and reports it failed"""
    _scan(node, [CU])
    result = _scan(node, [], status="failed", error="Blocked by policy: ...",
                   policy={"drivers_excluded": False, "drivers_excluded_by": [], "online_blocked": True, "blocked": True})
    assert result["scan"] == "failed"
    assert set(_available(node)) == {KB_CU}
    status = _status(node)
    assert status["status"] == "failed" and status["policy"]["blocked"] is True
    assert status["error"].startswith("Blocked by policy")


def test_older_agents_send_no_policy(node):
    _scan(node, [CU])
    assert "drivers_excluded" not in (_status(node)["policy"] or {})  # only what the server applied (its setting)
    r = requests.get(f"{API_URL}/api/v1/inventory/update-client/{node}", headers=HEADERS, timeout=10)
    assert "searchPolicy" not in r.json()["data"]


def test_scan_status_needs_a_user_permission(node):
    """Same permissions as the neighbouring routes: the agent key alone does not read a node's search"""
    r = requests.get(f"{API_URL}/api/v1/patches/scan-status/{node}", headers={"X-API-Key": API_KEY}, timeout=10)
    assert r.status_code in (401, 403)
