"""Findings of one node (the node page's "Show all security findings" link, ?node=<UUID>).

The page ignored the parameter and showed the whole fleet. The API now resolves `node` (UUID, agent node
ID or hostname, exact - srv-1 never matches srv-10) and matches findings stored under any of the node's
names; paging and filters are bounded (4xx, not 500).
"""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
AGENT = {"X-API-Key": os.getenv("INVENTORY_API_KEY", ""), "Content-Type": "application/json"}


def _admin():
    return {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}


def _register(host, node_id):
    r = requests.post(f"{API}/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": host, "nodeId": node_id, "system": {"os": {"name": "Microsoft Windows 11 Pro"}}})
    assert r.ok, r.text
    r = requests.get(f"{API}/nodes/{node_id}", headers=_admin(), timeout=30)
    assert r.ok, r.text
    return r.json()["id"]


def _finding(name_in_finding, drops=150):
    r = requests.post(f"{API}/agents/{name_in_finding}/health", headers=AGENT, timeout=30,
                      json={"drop_count": drops, "queue_depth": 5})
    assert r.ok, r.text


def _get(**params):
    return requests.get(f"{API}/findings", headers=_admin(), params=params, timeout=30)


@pytest.fixture(scope="module")
def nodes():
    tag = uuid.uuid4().hex[:6]
    one = {"host": f"fnd-{tag}-1", "agent": f"agent-{tag}-1"}
    ten = {"host": f"fnd-{tag}-10", "agent": f"agent-{tag}-10"}
    for n in (one, ten):
        n["id"] = _register(n["host"], n["agent"])
    # the agents name themselves differently: one by its node ID, the other's finding by hostname and UUID
    _finding(one["agent"])
    _finding(ten["host"])
    _finding(ten["id"])
    return one, ten


def test_filter_by_uuid_returns_only_that_node(nodes):
    one, ten = nodes
    data = _get(node=one["id"]).json()
    assert data["node"]["hostname"] == one["host"]
    assert data["total"] == 1
    assert {f["node_uuid"] for f in data["findings"]} == {one["id"]}
    assert data["findings"][0]["node_hostname"] == one["host"]


def test_findings_under_hostname_and_uuid_both_count(nodes):
    _, ten = nodes
    for ref in (ten["id"], ten["host"], ten["agent"], ten["host"].upper()):
        data = _get(node=ref).json()
        assert data["total"] == 2, ref
        assert {f["node_uuid"] for f in data["findings"]} == {ten["id"]}


def test_hostname_is_exact_not_a_prefix(nodes):
    one, ten = nodes
    data = _get(node=one["host"]).json()
    assert data["node"]["id"] == one["id"]
    assert all(f["node_uuid"] == one["id"] for f in data["findings"])


def test_unknown_node_is_404_not_the_fleet():
    assert _get(node=str(uuid.uuid4())).status_code == 404
    assert _get(node="no-such-node-xyz").status_code == 404


def test_paging_bounds(nodes):
    _, ten = nodes
    assert _get(node=ten["id"], limit=1).json()["findings"].__len__() == 1
    beyond = _get(node=ten["id"], offset=1000).json()
    assert beyond["findings"] == [] and beyond["total"] == 2
    assert _get(limit=500).status_code == 200
    for bad in ({"limit": 0}, {"limit": 501}, {"offset": -1}, {"limit": "x"}):
        assert _get(**bad).status_code == 422, bad


def test_bad_filters_are_400():
    assert _get(severity="urgent").status_code == 400
    assert _get(status="closed").status_code == 400


def test_bad_ids_and_states_are_4xx(nodes):
    one, _ = nodes
    assert requests.get(f"{API}/findings/not-a-uuid", headers=_admin(), timeout=30).status_code == 422
    fid = _get(node=one["id"]).json()["findings"][0]["id"]
    r = requests.put(f"{API}/findings/{fid}", headers=_admin(), json={"status": "closed"}, timeout=30)
    assert r.status_code == 400
    r = requests.put(f"{API}/findings/{fid}", headers=_admin(), json={"status": "acknowledged"}, timeout=30)
    assert r.status_code == 200 and r.json()["status"] == "acknowledged"
