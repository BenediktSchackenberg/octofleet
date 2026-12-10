"""Field names of GET /api/v1/inventory/hotfixes/{node}, which the node page's Updates tab reads."""
import os
import uuid

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
HEADERS = {"X-API-Key": os.getenv("INVENTORY_API_KEY") or "", "Content-Type": "application/json"}


def user_headers():
    token = os.getenv("TEST_ADMIN_TOKEN")
    if not token:
        login = requests.post(f"{API_URL}/api/v1/auth/login", timeout=10, json={
            "username": os.getenv("TEST_USERNAME", "admin"),
            "password": os.getenv("TEST_PASSWORD", "Octofleet2026!"),
        })
        assert login.status_code == 200, login.text
        token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_update_history_returns_kb_date_and_result():
    hostname = f"hotfix-fields-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/hotfixes", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname,
        "hotfixes": [{"hotfixId": "KB5000001", "description": "Security Update", "installedOn": "2026-10-16"}],
        "updateHistory": [{"updateId": "u-1", "kbId": "KB2267602", "title": "Security Intelligence Update (KB2267602)",
                           "installedOn": "2026-11-01T08:00:00Z", "operation": "Installation", "resultCode": "Succeeded"}],
    })
    assert r.status_code == 200, r.text

    r = requests.get(f"{API_URL}/api/v1/inventory/hotfixes/{hostname}", headers=user_headers(), timeout=10)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    hotfix = data["hotfixes"][0]
    assert hotfix["hotfixId"] == "KB5000001"
    assert hotfix["installedOn"].startswith("2026-10-16")
    entry = data["updateHistory"][0]
    assert entry["kbId"] == "KB2267602"
    assert entry["installedOn"].startswith("2026-11-01")
    assert entry["resultCode"] == "Succeeded"


def test_update_history_keeps_each_result():
    """An update installed a second time has the same update ID: its failed and its successful attempt
    are both kept; repeated successes of one update stay one row (the newest)"""
    hostname = f"hotfix-attempts-{uuid.uuid4().hex[:8]}"
    title = "2026-11 Cumulative Update for Microsoft server operating system (KB5136489)"
    r = requests.post(f"{API_URL}/api/v1/inventory/hotfixes", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname,
        "hotfixes": [{"hotfixId": "KB5136489", "description": "Update", "installedOn": "2026-11-15"}],
        "updateHistory": [  # the agent sends the newest first
            {"updateId": "cu-1", "kbId": "KB5136489", "title": title, "installedOn": "2026-11-15T15:23:09Z",
             "operation": "Installation", "resultCode": "Succeeded"},
            {"updateId": "app-1", "kbId": None, "title": "9NRZT3Q9R3DL-Microsoft.WindowsAppRuntime", "installedOn": "2026-11-15T09:00:00Z",
             "operation": "Installation", "resultCode": "Succeeded"},
            {"updateId": "cu-1", "kbId": "KB5136489", "title": title, "installedOn": "2026-11-15T14:44:22Z",
             "operation": "Installation", "resultCode": "Failed"},
            {"updateId": "app-1", "kbId": None, "title": "9NRZT3Q9R3DL-Microsoft.WindowsAppRuntime", "installedOn": "2026-11-14T09:00:00Z",
             "operation": "Installation", "resultCode": "Succeeded"},
        ],
    })
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/inventory/hotfixes/{hostname}", headers=user_headers(), timeout=10)
    assert r.status_code == 200, r.text
    history = r.json()["data"]["updateHistory"]
    assert [(e["updateId"], e["resultCode"], e["installedOn"][:10]) for e in history] == [
        ("cu-1", "Succeeded", "2026-11-15"), ("cu-1", "Failed", "2026-11-15"), ("app-1", "Succeeded", "2026-11-15")]



def test_hotfix_title_from_another_node_and_history_category_from_the_catalog():
    """A hotfix without a history entry on its node gets the title another node's history has for the
    KB; a history entry without a KB gets the category (driver) its key has in the patch catalog."""
    tag = uuid.uuid4().hex[:8]
    kb = f"KB9{int(tag, 16) % 10**6:06d}"
    other, node = f"hotfix-title-a-{tag}", f"hotfix-title-b-{tag}"
    driver_id = f"{tag}-1111-4222-8333-944455556666"
    title = f"2026-11 Servicing Stack Update for Windows 11 ({kb})"
    r = requests.post(f"{API_URL}/api/v1/inventory/hotfixes", headers=HEADERS, timeout=30, json={
        "hostname": other, "nodeId": other, "hotfixes": [],
        "updateHistory": [{"updateId": f"ssu-{tag}", "kbId": kb, "title": title,
                           "installedOn": "2026-11-12T03:00:00Z", "operation": "Installation", "resultCode": "Succeeded"}],
    })
    assert r.status_code == 200, r.text
    r = requests.post(f"{API_URL}/api/v1/inventory/hotfixes", headers=HEADERS, timeout=30, json={
        "hostname": node, "nodeId": node,
        "hotfixes": [{"hotfixId": kb, "description": "Security Update", "installedOn": "2026-11-12"},
                     {"hotfixId": "KB1", "description": "Update", "installedOn": "2026-11-12"}],
        "updateHistory": [{"updateId": f"{driver_id}@200", "title": "Lenovo - System - 26.10.0.6",
                           "installedOn": "2026-11-20T03:00:00Z", "operation": "Installation", "resultCode": "Succeeded"},
                          {"updateId": f"edge-{tag}", "title": "Microsoft Edge-Stable Channel Version 156 Update",
                           "installedOn": "2026-11-19T03:00:00Z", "operation": "Installation", "resultCode": "Succeeded"}],
    })
    assert r.status_code == 200, r.text
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=HEADERS, timeout=30, json={
        "node_id": node, "scan": {"status": "succeeded", "source": "windows_update", "result_code": 2},
        "patches": [{"kb_id": f"UPDATE-{tag}", "title": "Lenovo - System - 26.10.0.6", "category": "driver",
                     "update_id": driver_id}],
    })
    assert r.status_code == 200, r.text

    r = requests.get(f"{API_URL}/api/v1/inventory/hotfixes/{node}", headers=user_headers(), timeout=10)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    by_kb = {h["hotfixId"]: h for h in data["hotfixes"]}
    assert by_kb[kb]["title"] == title
    assert by_kb["KB1"]["title"] is None
    by_title = {e["title"]: e for e in data["updateHistory"]}
    assert by_title["Lenovo - System - 26.10.0.6"]["category"] == "driver"
    assert by_title["Microsoft Edge-Stable Channel Version 156 Update"]["category"] is None



def test_history_category_of_a_feature_update_listed_by_its_kb():
    """A feature update has no KB in its title, so its history entry has none; the agent lists it by the KB
    Windows Update gives for it (KBArticleIDs). The history entry still gets the catalog's category, by the
    catalog entry with the same title."""
    tag = uuid.uuid4().hex[:8]
    node = f"hotfix-feature-{tag}"
    kb = f"KB8{int(tag, 16) % 10**6:06d}"
    title = f"Windows 11, version 26H2 build {tag}"
    feature_id = f"{tag}-7db0-4222-8333-944455556666"
    r = requests.post(f"{API_URL}/api/v1/inventory/hotfixes", headers=HEADERS, timeout=30, json={
        "hostname": node, "nodeId": node, "hotfixes": [],
        "updateHistory": [{"updateId": f"{feature_id}@1", "title": title,
                           "installedOn": "2026-12-06T12:00:00Z", "operation": "Installation", "resultCode": "Succeeded"},
                          {"updateId": f"other-{tag}", "title": f"Some other update {tag}",
                           "installedOn": "2026-12-05T12:00:00Z", "operation": "Installation", "resultCode": "Succeeded"}],
    })
    assert r.status_code == 200, r.text
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=HEADERS, timeout=30, json={
        "node_id": node, "scan": {"status": "succeeded", "source": "windows_update", "result_code": 2},
        "patches": [{"kb_id": kb, "title": title, "category": "feature", "update_id": feature_id}],
    })
    assert r.status_code == 200, r.text

    r = requests.get(f"{API_URL}/api/v1/inventory/hotfixes/{node}", headers=user_headers(), timeout=10)
    assert r.status_code == 200, r.text
    by_title = {e["title"]: e for e in r.json()["data"]["updateHistory"]}
    assert by_title[title]["kbId"] is None
    assert by_title[title]["category"] == "feature"
    assert by_title[f"Some other update {tag}"]["category"] is None


def test_hotfix_name_and_kind_from_the_servicing_package():
    """The agent (0.9.52+) sends the name and kind of a KB's servicing package: a servicing stack update or an
    enablement package gets its name; the node's own history title still wins; an unknown kind is dropped."""
    tag = uuid.uuid4().hex[:8]
    node = f"hotfix-cbs-{tag}"
    r = requests.post(f"{API_URL}/api/v1/inventory/hotfixes", headers=HEADERS, timeout=30, json={
        "hostname": node, "nodeId": node,
        "hotfixes": [
            {"hotfixId": "KB5132688", "description": "Security Update", "installedOn": "2026-11-12",
             "title": "Servicing Stack 10.0.26100.9971", "kind": "servicingStack"},
            {"hotfixId": "KB5054156", "description": "Update", "installedOn": "2025-11-30",
             "title": "Feature Update for Windows 11 25H2 via Enablement Package (KB5054156)", "kind": "enablement"},
            {"hotfixId": "KB5132061", "description": "Security Update", "installedOn": "2026-11-12",
             "title": "package name", "kind": "cumulative"},
            {"hotfixId": "KB5000009", "description": "Update", "installedOn": "2026-11-12", "title": "  ", "kind": "<script>"},
        ],
        "updateHistory": [{"updateId": f"cu-{tag}", "kbId": "KB5132061", "title": "2026-11 Security Update (KB5132061) (26300.9974)",
                           "installedOn": "2026-11-12T03:00:00Z", "operation": "Installation", "resultCode": "Succeeded"}],
    })
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/inventory/hotfixes/{node}", headers=user_headers(), timeout=10)
    assert r.status_code == 200, r.text
    by_kb = {h["hotfixId"]: h for h in r.json()["data"]["hotfixes"]}
    assert by_kb["KB5132688"]["title"] == "Servicing Stack 10.0.26100.9971" and by_kb["KB5132688"]["kind"] == "servicingStack"
    assert by_kb["KB5054156"]["kind"] == "enablement" and "Enablement Package" in by_kb["KB5054156"]["title"]
    assert by_kb["KB5132061"]["title"] == "2026-11 Security Update (KB5132061) (26300.9974)", "the node's history title wins"
    assert by_kb["KB5132061"]["kind"] == "cumulative"
    assert by_kb["KB5000009"]["kind"] is None, "an unknown kind is not stored"


def test_hotfix_servicing_state():
    """The agent sends each KB package's servicing state as DISM shows it: kept for known names, dropped otherwise
    (seen 2026-12-11: an installed cumulative update showed "Failed" from a later failed attempt in the history)."""
    node = f"hotfix-state-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/hotfixes", headers=HEADERS, timeout=30, json={
        "hostname": node, "nodeId": node,
        "hotfixes": [
            {"hotfixId": "KB5143580", "description": "Security Update", "installedOn": "2026-12-10", "kind": "cumulative",
             "state": "installPending"},
            {"hotfixId": "KB5137282", "description": "Update", "installedOn": "2026-12-10", "state": "installed"},
            {"hotfixId": "KB5000010", "description": "Update", "installedOn": "2026-12-10", "state": "<b>staged</b>"},
            {"hotfixId": "KB5000011", "description": "Update", "installedOn": "2026-12-10"},
        ],
        "updateHistory": [],
    })
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/inventory/hotfixes/{node}", headers=user_headers(), timeout=10)
    assert r.status_code == 200, r.text
    by_kb = {h["hotfixId"]: h["state"] for h in r.json()["data"]["hotfixes"]}
    assert by_kb == {"KB5143580": "installPending", "KB5137282": "installed", "KB5000010": None, "KB5000011": None}


def test_product_updates_from_the_installed_programs():
    """SQL Server, Exchange and other products install their updates with their own setup: Windows and DISM do not list
    them, their installed program does (user 2026-12-11: "SQL packages are not reflected by DISM"). Update names only,
    each KB once, not the KBs Windows lists already; newest first."""
    node = f"hotfix-product-{uuid.uuid4().hex[:8]}"
    common = {"hostname": node, "nodeId": node}
    r = requests.post(f"{API_URL}/api/v1/inventory/software", headers=HEADERS, timeout=30, json={**common, "programs": [
        {"name": "Hotfix 3570 for SQL Server 2017 (KB9950002) (64-bit)", "version": "14.0.3570.2", "installDate": "20261114"},
        {"name": "Hotfix 3560 for SQL Server 2017 (KB9950001) (64-bit)", "version": "14.0.3560.2", "installDate": "20261016"},
        {"name": "Security Update for Exchange Server Subscription Edition (KB9950003)", "version": "15.2.2562.37"},
        {"name": "Microsoft Report Viewer Redistributable 2008 (KB9950004)", "version": "9.0.30731"},
        {"name": "Update for Windows (KB9950005)", "version": "1.0"},
        {"name": "Microsoft SQL Server 2017 (64-bit)", "version": "14.0.1000.169"},
    ]})
    assert r.status_code == 200, r.text
    r = requests.post(f"{API_URL}/api/v1/inventory/hotfixes", headers=HEADERS, timeout=30, json={
        **common, "hotfixes": [{"hotfixId": "KB9950005", "description": "Update", "installedOn": "2026-11-12"}], "updateHistory": []})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/inventory/hotfixes/{node}", headers=user_headers(), timeout=10)
    assert r.status_code == 200, r.text
    products = r.json()["data"]["productUpdates"]
    assert [p["kbId"] for p in products] == ["KB9950002", "KB9950001", "KB9950003"], products
    assert products[0]["title"] == "Hotfix 3570 for SQL Server 2017 (KB9950002) (64-bit)" and products[0]["version"] == "14.0.3570.2"
    assert products[0]["installedOn"].startswith("2026-11-14") and products[2]["installedOn"] is None
