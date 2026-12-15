"""Settings -> Failover clusters: GET/PUT /api/v1/settings/failover-clusters (auto / on / off), audited; Auto shows
Fleet -> Clusters once a node has reported a cluster; Off tells the agents (live-data answer) to skip the detailed
cluster inventory, while the membership is still stored."""
import os
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}
AGENT = {"X-API-Key": API_KEY or "", "Content-Type": "application/json"}
URL = f"{API_URL}/api/v1/settings/failover-clusters"


@pytest.fixture
def restore():
    yield
    requests.put(URL, headers=HEADERS, json={"mode": "auto"}, timeout=10)


def put(mode):
    r = requests.put(URL, headers=HEADERS, json={"mode": mode}, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def live_answer(host):
    r = requests.post(f"{API_URL}/api/v1/live-data", headers=AGENT, timeout=10,
                      json={"nodeId": host, "metrics": {"cpuPercent": 3, "memoryPercent": 40, "diskPercent": 50}})
    assert r.status_code == 200, r.text
    return r.json()


def push_cluster(host, cid, with_inventory=True):
    cluster = {"member": True, "state": "member", "name": f"SETCLU-{host[-6:]}", "nodes": [host], "s2d": False,
               "error": None}
    if with_inventory:
        cluster["inventory"] = {"id": cid, "idSource": "wmi", "name": cluster["name"], "s2d": False,
                                "readAt": "2026-12-13T09:00:00Z",
                                "parts": {"nodes": {"ok": True, "ms": 5, "items": [{"name": host, "state": 0,
                                                                                     "stateName": "Up"}]}}}
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": host, "nodeId": host,
                            "system": {"os": {"name": "Microsoft Windows Server 2025 Datacenter"}, "cluster": cluster}})
    assert r.status_code == 200, r.text


def test_default_is_auto_and_bad_modes_are_refused():
    r = requests.get(URL, headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["default"] == "auto"
    assert body["mode"] == "auto"
    assert body["shown"] == body["clustersKnown"]
    assert body["detail"] is True
    for bad in ({"mode": "maybe"}, {}, {"mode": None}):
        r = requests.put(URL, headers=HEADERS, json=bad, timeout=10)
        assert r.status_code == 400, r.text
    # the generic settings endpoint does not write it around the audit
    r = requests.put(f"{API_URL}/api/v1/settings/failover_clusters", headers=HEADERS, json={"value": "off"}, timeout=10)
    assert r.status_code == 400, r.text


def test_needs_a_login():
    assert requests.get(URL, timeout=10).status_code in (401, 403)
    assert requests.put(URL, json={"mode": "off"}, timeout=10).status_code in (401, 403)


def test_off_on_auto_the_link_and_the_agents_detail_switch(restore):
    host = f"SETCLU-{uuid.uuid4().hex[:6].upper()}"
    cid = str(uuid.uuid4())
    push_cluster(host, cid)

    off = put("off")
    assert (off["mode"], off["shown"], off["detail"]) == ("off", False, False)
    assert off["clustersKnown"] is True
    assert live_answer(host)["clusterDetail"] is False
    # an Off agent still sends its membership: stored (the restart guard uses it), the cluster link stays
    push_cluster(host, None, with_inventory=False)
    node = requests.get(f"{API_URL}/api/v1/nodes/{host}", headers=HEADERS, timeout=10).json()
    r = requests.get(f"{API_URL}/api/v1/inventory/system/{node['id']}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["cluster"]["state"] == "member"
    assert r.json()["data"]["cluster"]["clusterId"] == cid

    on = put("on")
    assert (on["mode"], on["shown"], on["detail"]) == ("on", True, True)
    assert live_answer(host)["clusterDetail"] is True

    auto = put("auto")
    # a cluster is known (pushed above): Auto shows the link
    assert (auto["mode"], auto["clustersKnown"], auto["shown"], auto["detail"]) == ("auto", True, True, True)
    assert requests.get(URL, headers=HEADERS, timeout=10).json()["mode"] == "auto"

    r = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS,
                     params={"action": "settings.failover_clusters", "limit": 5}, timeout=10)
    assert r.status_code == 200, r.text
    entries = [e for e in r.json()["entries"] if e["action"] == "settings.failover_clusters"]
    assert entries, r.text
