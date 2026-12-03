"""Windows update lists: drivers are typed "driver" and carry no severity (older agents sent "moderate" as a
default, agents from 0.9.51 send none); unknown severities/categories are stored as none / "security"
instead of failing patch_catalog's checks with a 500; install outcomes name a KB-less update by its title."""
import os
import random
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}

HEX = f"{random.randint(0, 0xFFFFFFFF):08x}"
NEW_DRIVER, OLD_DRIVER, ODD = f"UPDATE-{HEX}", f"UPDATE-{HEX[::-1]}", f"UPDATE-{HEX[:4]}abcd"
KB_CU = f"KB59{random.randint(10000, 99999)}"
PATCHES = [
    # agent 0.9.51: no severity for a driver
    {"kb_id": NEW_DRIVER, "title": "Lenovo System Driver Update (26.10.0.6)", "category": "driver",
     "update_id": f"{HEX}-1111-4222-8333-944455556666"},
    # agent 0.9.50 and older: "moderate" as the default for everything without a severity
    {"kb_id": OLD_DRIVER, "title": "Apple, Inc. USBDevice Driver Update (552.0.0.0)", "category": "driver", "severity": "moderate"},
    {"kb_id": KB_CU, "title": f"2026-11 Cumulative Update ({KB_CU})", "category": "security", "severity": "Critical"},
    # values the catalog's checks would refuse
    {"kb_id": ODD, "title": "Odd update", "category": "update", "severity": "Hoch"},
]


@pytest.fixture
def node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = f"classify-win-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname, "system": {"os": {"name": "Microsoft Windows 11 Pro"}}})
    assert r.status_code == 200, r.text
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=HEADERS, timeout=10, json={
        "node_id": hostname, "scan": {"status": "succeeded", "source": "windows_update"}, "patches": PATCHES})
    assert r.status_code == 200, r.text
    return hostname


def _available(hostname):
    r = requests.get(f"{API_URL}/api/v1/patches/available/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return {u["kb_id"]: u for u in r.json()["updates"]}


def _catalog(kb):
    r = requests.get(f"{API_URL}/api/v1/patches/catalog", headers=HEADERS, params={"search": kb}, timeout=10)
    assert r.status_code == 200, r.text
    return next(p for p in r.json()["items"] if p["kb_id"] == kb)


def test_drivers_have_no_severity(node):
    updates = _available(node)
    for kb in (NEW_DRIVER, OLD_DRIVER):
        assert updates[kb]["category"] == "driver"
        assert updates[kb]["severity"] is None, f"{kb}: a driver has no MSRC severity"
        assert _catalog(kb)["severity"] is None
    assert updates[KB_CU]["severity"] == "critical"


def test_unknown_values_are_stored_safely(node):
    """Before: the unknown category hit patch_catalog's check (500) and the whole list was lost"""
    odd = _available(node)[ODD]
    assert odd["severity"] is None
    assert odd["category"] == "security"


def test_install_outcome_names_a_kbless_update(node):
    r = requests.get(f"{API_URL}/api/v1/nodes/{node}", headers=HEADERS, timeout=10)
    uuid_ = r.json()["id"]
    r = requests.patch(f"{API_URL}/api/v1/patches/catalog/{_catalog(NEW_DRIVER)['id']}/approve", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "Install updates", "targetType": "device", "targetId": uuid_, "commandType": "patch_install",
        "commandData": {"kb_ids": [NEW_DRIVER]}})
    assert r.status_code == 200, r.text
    job_id = r.json()["id"]
    pending = requests.get(f"{API_URL}/api/v1/jobs/pending/{node}", headers=HEADERS, timeout=10).json()
    job = next(j for j in (pending.get("jobs", pending) if isinstance(pending, dict) else pending) if str(j["jobId"]) == job_id)
    stdout = ('=== MAIN COMMAND ===\n{"installed": ["%s"], "failed": [], "reboot_required": false, '
              '"outcomes": {"%s": {"outcome": "installed"}}, "titles": {"%s": "Lenovo System Driver Update (26.10.0.6)"}}\n'
              % (NEW_DRIVER, NEW_DRIVER, NEW_DRIVER))
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{job['instanceId']}/result", headers=HEADERS, timeout=10,
                      json={"success": True, "exitCode": 0, "stdout": stdout, "stderr": ""})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/patches/install-outcomes/{node}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    outcome = next(o for o in r.json()["outcomes"] if o["kb_id"] == NEW_DRIVER)
    assert outcome["title"] == "Lenovo System Driver Update (26.10.0.6)"
