"""Driver updates: "Include driver updates" resolves node > group > fleet; off leaves drivers out of a scan
(unless the agent searched with "Include drivers this time") and out of every automatic installation (fleet
installation, group jobs at the agent's poll); superseded updates are marked when the scan is stored;
"Clear drivers" removes the listed drivers but keeps the ones a running installation installs."""
import os
import random
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}
AGENT = {"X-API-Key": API_KEY or "", "Content-Type": "application/json"}

HEX = f"{random.randint(0x10000000, 0xFFFFFFFF):08x}"
KB_NEW, KB_OLD = f"KB57{random.randint(10000, 99999)}", f"KB56{random.randint(10000, 99999)}"
GPU = "PCI\\VEN_8086&DEV_A7A0"


def _driver(n, version, date, cls="Extension"):
    uid = f"{HEX[:7]}{n}-0000-4000-8000-000000000001"
    return {"kb_id": f"UPDATE-{uid[:8]}", "title": f"Intel Corporation - {cls} - {version}", "category": "driver",
            "update_id": uid, "driver": {"hardware_id": GPU, "model": "Intel(R) Graphics", "class": cls,
                                         "provider": "Intel Corporation", "ver_date": date}}


D92, D85, D84 = _driver(1, "32.0.101.7092", "2026-10-02"), _driver(2, "32.0.101.7085", "2026-09-04"), _driver(3, "32.0.101.7084", "2026-09-04")
CU_NEW = {"kb_id": KB_NEW, "title": f"2026-12 Cumulative Update ({KB_NEW})", "category": "security", "severity": "Critical",
          "update_id": f"{HEX}-1200-4000-8000-000000000001", "superseded_ids": [f"{HEX}-1100-4000-8000-000000000001"]}
CU_OLD = {"kb_id": KB_OLD, "title": f"2026-11 Cumulative Update ({KB_OLD})", "category": "security", "severity": "Critical",
          "update_id": f"{HEX}-1100-4000-8000-000000000001"}
ALL = [CU_NEW, CU_OLD, D92, D85, D84]


def _node():
    hostname = f"drv-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname, "system": {"os": {"name": "Microsoft Windows 11 Pro"}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    return hostname, r.json()["id"]


def _scan(hostname, patches, this_time=False):
    scan = {"status": "succeeded", "source": "wsus", "server": "https://wsus.example.test:8531",
            "policy": {"drivers_excluded": not this_time, "drivers_excluded_by": [{"policy": "excludeWuDriversInQualityUpdate", "origin": "gpo"}],
                       "online_blocked": False, "blocked": False}}
    if this_time:
        scan["drivers_this_time"] = True
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=AGENT, timeout=10,
                      json={"node_id": hostname, "scan": scan, "patches": patches})
    assert r.status_code == 200, r.text


def _available(node):
    r = requests.get(f"{API_URL}/api/v1/patches/available/{node}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def _put(path, value):
    r = requests.put(f"{API_URL}/api/v1/patches/update-settings{path}", headers=HEADERS, timeout=10, json={"include_drivers": value})
    assert r.status_code == 200, r.text
    return r.json()


def _effective(node):
    r = requests.get(f"{API_URL}/api/v1/patches/update-settings/nodes/{node}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["effective"]


@pytest.fixture
def node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname, node_uuid = _node()
    yield hostname, node_uuid
    _put(f"/nodes/{node_uuid}", None)


@pytest.fixture
def group(node):
    r = requests.post(f"{API_URL}/api/v1/groups", headers=HEADERS, timeout=10, json={"name": f"drivers-{uuid.uuid4().hex[:8]}"})
    assert r.status_code in (200, 201), r.text
    group_id = r.json()["group"]["id"]
    r = requests.post(f"{API_URL}/api/v1/groups/{group_id}/members", headers=HEADERS, timeout=10, json={"nodeIds": [node[1]]})
    assert r.status_code in (200, 201), r.text
    yield group_id
    requests.delete(f"{API_URL}/api/v1/groups/{group_id}?confirm=true", headers=HEADERS, timeout=10)


@pytest.fixture
def fleet_restored():
    before = requests.get(f"{API_URL}/api/v1/patches/update-settings", headers=HEADERS, timeout=10).json()["include_drivers"]
    yield
    _put("", before)


def test_setting_resolves_node_group_fleet(node, group, fleet_restored):
    hostname, node_uuid = node
    assert _effective(hostname) in ({"include_drivers": True, "source": "default", "group": None},
                                    {"include_drivers": True, "source": "fleet", "group": None})
    _put("", False)
    assert _effective(hostname)["source"] == "fleet" and _effective(hostname)["include_drivers"] is False
    _put(f"/groups/{group}", True)
    eff = _effective(hostname)
    assert eff["source"] == "group" and eff["include_drivers"] is True and eff["group"]["id"] == group
    _put(f"/nodes/{hostname}", False)  # by agent ID: the node route resolves it
    assert _effective(node_uuid) == {"include_drivers": False, "source": "node", "group": None}
    _put(f"/nodes/{node_uuid}", None)
    assert _effective(node_uuid)["source"] == "group"
    r = requests.get(f"{API_URL}/api/v1/patches/update-settings/groups/{group}", headers=HEADERS, timeout=10)
    assert r.json() == {"include_drivers": True, "fleet": False}


def test_off_leaves_drivers_out_unless_this_time(node, group):
    hostname, node_uuid = node
    _put(f"/groups/{group}", False)
    _scan(hostname, ALL)
    listed = _available(node_uuid)
    assert {u["kb_id"] for u in listed["updates"]} == {KB_NEW, KB_OLD}
    assert listed["drivers"]["excluded"] and listed["drivers"]["setting"]["source"] == "group"
    r = requests.get(f"{API_URL}/api/v1/patches/scan-status/{node_uuid}", headers=HEADERS, timeout=10)
    assert r.json()["data"]["policy"]["setting"]["include_drivers"] is False
    # a manual "Include drivers this time" search keeps them
    _scan(hostname, ALL, this_time=True)
    listed = _available(node_uuid)
    assert {u["kb_id"] for u in listed["updates"]} == {u["kb_id"] for u in ALL}
    assert listed["drivers"]["this_time"] is True


def test_superseded_are_marked_once_per_scan(node):
    hostname, node_uuid = node
    _scan(hostname, ALL, this_time=True)
    rows = {u["kb_id"]: u for u in _available(node_uuid)["updates"]}
    assert rows[KB_OLD]["superseded_by"] == KB_NEW and rows[KB_OLD]["superseded_by_title"] == CU_NEW["title"]
    assert rows[D85["kb_id"]]["superseded_by"] == D92["kb_id"] and rows[D84["kb_id"]]["superseded_by"] == D92["kb_id"]
    assert rows[KB_NEW]["superseded_by"] is None and rows[D92["kb_id"]]["superseded_by"] is None
    assert rows[D92["kb_id"]]["driver"] == {"hardware_id": GPU, "model": "Intel(R) Graphics", "class": "Extension",
                                            "provider": "Intel Corporation", "ver_date": "2026-10-02"}


def _approve(kbs):
    for kb in kbs:
        r = requests.get(f"{API_URL}/api/v1/patches/catalog", headers=HEADERS, params={"search": kb}, timeout=10)
        entry = next(p for p in r.json()["items"] if p["kb_id"] == kb)
        assert requests.patch(f"{API_URL}/api/v1/patches/catalog/{entry['id']}/approve", headers=HEADERS, timeout=10).status_code == 200


def _job_data(job_id):
    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    data = r.json().get("commandData") or r.json().get("command_data")
    return data


def test_fleet_install_skips_drivers_and_superseded(node, fleet_restored):
    hostname, node_uuid = node
    _put("", False)
    _scan(hostname, ALL, this_time=True)
    _approve([KB_NEW, KB_OLD, D92["kb_id"]])
    r = requests.post(f"{API_URL}/api/v1/patches/fleet/install", headers=HEADERS, timeout=10, json={"node_ids": [node_uuid]})
    assert r.status_code == 200, r.text
    job = r.json()["jobs"][0]
    assert _job_data(job["job_id"])["kb_ids"] == [KB_NEW]  # not the driver (off), not the superseded KB_OLD
    requests.post(f"{API_URL}/api/v1/jobs/{job['job_id']}/cancel", headers=HEADERS, timeout=10)


def test_group_job_leaves_drivers_out_at_the_poll(node, group):
    hostname, node_uuid = node
    _put(f"/groups/{group}", False)
    _scan(hostname, ALL, this_time=True)
    _approve([KB_NEW, D92["kb_id"]])
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "group install", "targetType": "group", "targetId": group, "commandType": "patch_install",
        "commandData": {"kb_ids": [KB_NEW, D92["kb_id"]]}})
    assert r.status_code == 200, r.text
    pending = requests.get(f"{API_URL}/api/v1/jobs/pending/{hostname}", headers=AGENT, timeout=10).json()["jobs"]
    payload = next(__import__("json").loads(j["commandPayload"]) for j in pending if j["jobId"] == r.json()["id"])
    assert payload["kb_ids"] == [KB_NEW]
    assert payload["skipped"] == {"drivers_excluded": [D92["kb_id"]], "superseded": []}


def test_include_drivers_only_for_one_node(group):
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "search", "targetType": "group", "targetId": group, "commandType": "patch_scan",
        "commandData": {"include_drivers": True}})
    assert r.status_code == 400 and "one node" in r.text


def test_clear_drivers_keeps_a_running_installation(node, group):
    hostname, node_uuid = node
    _put(f"/groups/{group}", False)
    _scan(hostname, ALL, this_time=True)
    # an installation of one driver from the "this time" list, not finished yet
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "install driver", "targetType": "device", "targetId": node_uuid, "commandType": "patch_install",
        "commandData": {"kb_ids": [D92["kb_id"]], "update_ids": {D92["kb_id"]: D92["update_id"]}, "include_drivers": True,
                        "approveForNode": True}})
    assert r.status_code == 200, r.text
    install_job = r.json()["id"]
    r = requests.post(f"{API_URL}/api/v1/patches/available/{node_uuid}/clear-drivers", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json() == {"removed": 2, "kept": 1}
    left = {u["kb_id"] for u in _available(node_uuid)["updates"]}
    assert left == {KB_NEW, KB_OLD, D92["kb_id"]}
    # the next scheduled search (drivers excluded) does not bring them back
    _scan(hostname, ALL)
    assert {u["kb_id"] for u in _available(node_uuid)["updates"]} == {KB_NEW, KB_OLD}
    requests.post(f"{API_URL}/api/v1/jobs/{install_job}/cancel", headers=HEADERS, timeout=10)


def test_permissions(node):
    hostname, node_uuid = node
    agent_only = {"X-API-Key": API_KEY, "Content-Type": "application/json"}
    assert requests.put(f"{API_URL}/api/v1/patches/update-settings", headers=agent_only, timeout=10,
                        json={"include_drivers": False}).status_code in (401, 403)
    assert requests.post(f"{API_URL}/api/v1/patches/available/{node_uuid}/clear-drivers", headers=agent_only,
                         timeout=10).status_code in (401, 403)
    assert requests.put(f"{API_URL}/api/v1/patches/update-settings/nodes/{node_uuid}", headers=HEADERS, timeout=10,
                        json={"include_drivers": "no"}).status_code == 400
    assert requests.get(f"{API_URL}/api/v1/patches/update-settings/nodes/not-a-node-{HEX}", headers=HEADERS,
                        timeout=10).status_code == 404
