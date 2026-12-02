"""Vulnerabilities of one node: by id, agent ID or hostname, with total count and an optional limit, and grouped by update."""
import os
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def registered():
    """A node registered like an agent whose agent ID is not its hostname (as on real fleets, e.g.
    agent ID "app" on host "srv-app-01"); returns (hostname, node uuid, agent ID)."""
    assert API_KEY, "INVENTORY_API_KEY must be set"
    suffix = uuid.uuid4().hex[:8]
    hostname, agent_id = f"node-vulns-test-{suffix}", f"vulns-agent-{suffix}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": agent_id,
                            "hardware": {"cpu": {"name": "Test CPU", "cores": 2}, "ram": {"totalGB": 4}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{agent_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["hostname"] == hostname
    return hostname, r.json()["id"], agent_id


@pytest.fixture(scope="module")
def node(registered):
    """(hostname, node uuid) of the registered node."""
    return registered[:2]


def node_ref(registered, by):
    hostname, node_id, agent_id = registered
    return {"hostname": hostname, "id": node_id, "agent_id": agent_id}[by]


@pytest.mark.parametrize("by", ["hostname", "id", "agent_id"])
def test_node_vulnerabilities_by_hostname_id_or_agent_id(registered, node, by):
    hostname, node_id = node
    ref = node_ref(registered, by)
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/node/{ref}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["node"] == {"id": node_id, "hostname": hostname}
    assert isinstance(body["vulnerabilities"], list)
    assert body["count"] == len(body["vulnerabilities"])


def test_limit_keeps_the_total_count(node):
    hostname, _ = node
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/node/{hostname}?limit=1", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["vulnerabilities"]) <= 1
    assert body["count"] >= len(body["vulnerabilities"])


@pytest.mark.parametrize("by", ["hostname", "id", "agent_id"])
def test_scan_history_by_hostname_id_or_agent_id(registered, by):
    """The node page lists its scans with ?node= - opened from the nodes list, that is the agent ID."""
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/scans", params={"node": node_ref(registered, by)},
                     headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text


def test_unknown_node_is_404():
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/node/no-such-node-{uuid.uuid4().hex[:8]}", headers=HEADERS, timeout=10)
    assert r.status_code == 404, r.text


@pytest.mark.parametrize("by", ["hostname", "id", "agent_id"])
def test_groups_by_hostname_id_or_agent_id(registered, node, by):
    hostname, node_id = node
    ref = node_ref(registered, by)
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/node/{ref}/groups", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["node"] == {"id": node_id, "hostname": hostname}
    assert body["groups"] == [] and body["count"] == 0


def test_cves_of_one_update(node):
    hostname, _ = node
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/node/{hostname}?unit=linux&unit_version=7.0.0-38.38",
                     headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["vulnerabilities"] == []


def test_groups_of_unknown_node_is_404():
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/node/no-such-node-{uuid.uuid4().hex[:8]}/groups", headers=HEADERS, timeout=10)
    assert r.status_code == 404, r.text


def test_cves_of_an_update_across_nodes():
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/by-software/cves?unit=linux&unit_version=7.0.0-42.42",
                     headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == len(body["vulnerabilities"])
    # a node count per CVE, not every node's name
    assert all(isinstance(v["affected_nodes"], int) and "nodes" not in v for v in body["vulnerabilities"])


def test_nodes_of_an_update_one_page_at_a_time():
    software = requests.get(f"{API_URL}/api/v1/vulnerabilities/by-software", headers=HEADERS, timeout=10).json()["software"]
    assert all(isinstance(s["affected_nodes"], int) for s in software)
    unit, version, count = (software[0]["software_name"], software[0]["software_version"], software[0]["affected_nodes"]) \
        if software else ("no-such-update", "0", 0)
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/by-software/nodes",
                     params={"unit": unit, "unit_version": version, "limit": 1}, headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == count and len(body["nodes"]) == min(1, count)
    for node in body["nodes"]:
        assert set(node) == {"node_id", "hostname", "os_name", "os_version", "cves"} and node["cves"] > 0
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/by-software/nodes",
                     params={"unit": unit, "unit_version": version, "limit": 0}, headers=HEADERS, timeout=10)
    assert r.status_code == 422


def test_cancel_of_a_scan_that_is_not_running_is_409():
    r = requests.post(f"{API_URL}/api/v1/vulnerabilities/scans/999999999/cancel", headers=HEADERS, timeout=10)
    assert r.status_code == 409, r.text


def test_by_node_names_the_source_of_the_max_cvss():
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/by-node", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    for node in r.json()["nodes"]:
        for key in ("max_cvss_cve", "max_cvss_unit", "max_cvss_severity", "max_cvss_vector"):
            assert key in node
        if node["max_cvss"] is not None:
            assert node["max_cvss_cve"], node


def test_scores_come_with_their_cvss_vector():
    """Every score the UI shows can be labelled with its CVSS version."""
    summary = requests.get(f"{API_URL}/api/v1/vulnerabilities/summary", headers=HEADERS, timeout=10).json()
    assert all("cvss_vector" in c for c in summary["top_cves"])
    assert all("max_cvss_vector" in s for s in summary["top_vulnerable_software"])
    software = requests.get(f"{API_URL}/api/v1/vulnerabilities/by-software", headers=HEADERS, timeout=10).json()
    assert all("max_cvss_vector" in s for s in software["software"])
    for node in requests.get(f"{API_URL}/api/v1/vulnerabilities/by-node", headers=HEADERS, timeout=10).json()["nodes"]:
        listed = requests.get(f"{API_URL}/api/v1/vulnerabilities/node/{node['id']}?limit=5", headers=HEADERS, timeout=10).json()
        assert all("cvss_vector" in v for v in listed["vulnerabilities"])


def test_by_node_filters_by_critical_and_high():
    for severity in ("critical", "high"):
        r = requests.get(f"{API_URL}/api/v1/vulnerabilities/by-node?severity={severity}", headers=HEADERS, timeout=10)
        assert r.status_code == 200, r.text
        assert all(node[severity] > 0 for node in r.json()["nodes"]), severity
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/by-node?severity=medium", headers=HEADERS, timeout=10)
    assert r.status_code == 422, r.text



def test_list_counts_by_severity_and_pages(node):
    hostname, _ = node
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/node/{hostname}?limit=10&offset=0&severity=high&q=openssl",
                     headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body["severity_counts"]) == {"CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"}
    assert sum(body["severity_counts"].values()) == body["count"]
    assert body["matching"] <= body["count"] and len(body["vulnerabilities"]) <= min(10, body["matching"])
    assert body["offset"] == 0


def test_list_rejects_an_unknown_severity(node):
    hostname, _ = node
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/node/{hostname}?severity=bad", headers=HEADERS, timeout=10)
    assert r.status_code == 422, r.text


def test_groups_count_by_severity_and_list_old_kernels(node):
    hostname, _ = node
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/node/{hostname}/groups", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["old_kernels"] == []
    assert body["severity_counts"] == {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0, "UNKNOWN": 0}
    assert all(g["kernel_state"] != "old" for g in body["groups"])


def test_a_release_the_scan_cannot_check_is_not_shown_as_clean():
    """An openSUSE node: no advisory source - the API says so instead of a plain 0. An Arch node is
    partly checked (key packages against NVD) and says that."""
    hostname = f"suse-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname, "system": {"os": {"name": "openSUSE Leap", "version": "15.6"}}})
    assert r.status_code == 200, r.text
    groups = requests.get(f"{API_URL}/api/v1/vulnerabilities/node/{hostname}/groups", headers=HEADERS, timeout=10).json()
    assert groups["scan_support"]["supported"] is False and groups["scan_support"]["os"].startswith("openSUSE"), groups
    listed = requests.get(f"{API_URL}/api/v1/vulnerabilities/node/{hostname}?limit=1", headers=HEADERS, timeout=10).json()
    assert listed["scan_support"]["supported"] is False
    summary = requests.get(f"{API_URL}/api/v1/vulnerabilities/summary", headers=HEADERS, timeout=10).json()
    assert any((r["os"] or "").startswith("openSUSE") and r["nodes"] >= 1 for r in summary["not_scanned"]), summary["not_scanned"]
    arch = f"arch-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30, json={
        "hostname": arch, "nodeId": arch, "system": {"os": {"name": "Arch Linux", "version": "rolling"}}})
    assert r.status_code == 200, r.text
    support = requests.get(f"{API_URL}/api/v1/vulnerabilities/node/{arch}/groups", headers=HEADERS, timeout=10).json()["scan_support"]
    assert support["supported"] is True and support["partial"] is True, support


def test_fix_offered_fleet_wide_and_per_update():
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/fix-offered?limit=5", headers=HEADERS, timeout=30)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"nodes", "updates", "software", "stale"} and len(body["software"]) <= 5
    assert body["stale"] is False   # true only when the fleet query timed out and an earlier answer is returned
    for s in body["software"]:
        assert s["update_offered_nodes"] > 0 and isinstance(s["affected_nodes"], int)
    assert requests.get(f"{API_URL}/api/v1/vulnerabilities/fix-offered?limit=0", headers=HEADERS, timeout=10).status_code == 422
    # opening an update: totals and per CVE on how many nodes the fix is offered
    r = requests.get(f"{API_URL}/api/v1/vulnerabilities/by-software/cves?unit=no-such-update&unit_version=0",
                     headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["update_offered_nodes"] == 0 and r.json()["fix_offered_nodes"] == 0
    software = requests.get(f"{API_URL}/api/v1/vulnerabilities/by-software", headers=HEADERS, timeout=10).json()["software"]
    if software:
        unit, version = software[0]["software_name"], software[0]["software_version"]
        cves = requests.get(f"{API_URL}/api/v1/vulnerabilities/by-software/cves", params={"unit": unit, "unit_version": version},
                            headers=HEADERS, timeout=30).json()
        assert all(0 <= v["fix_offered_nodes"] <= v["affected_nodes"] for v in cves["vulnerabilities"])
        nodes = requests.get(f"{API_URL}/api/v1/vulnerabilities/by-software/nodes", params={"unit": unit, "unit_version": version},
                             headers=HEADERS, timeout=30).json()
        for node in nodes["nodes"]:
            assert "offered_version" in node and node["fixes"] >= 0
