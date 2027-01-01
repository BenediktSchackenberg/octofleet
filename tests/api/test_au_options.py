"""AUOptions 7 on Windows servers over the API: what a server's inventory says, who may switch it on, the number of the
preview, leaving a node and a group out, the job the agent gets and its answer in the audit log. Invented names."""
import json
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
KEY = os.getenv("INVENTORY_API_KEY") or ""
HEADERS = {"X-API-Key": KEY, "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}
AGENT = {"X-API-Key": KEY, "Content-Type": "application/json"}
URL = f"{API}/patches/au-options"


def server(value=3, origin="unknown", os_name="Microsoft Windows Server 2022 Standard", build="20348.2849"):
    name = f"auo-{uuid.uuid4().hex[:8]}"
    policies = [] if value is None else [{"key": "AU", "name": "AUOptions", "value": value, "origin": origin}]
    r = requests.post(f"{API}/inventory/full", headers=AGENT, timeout=30, json={
        "hostname": name, "nodeId": name, "system": {"os": {"name": os_name, "version": f"10.0.{build.split('.')[0]}", "build": build}},
        "security": {"updateClient": {"policies": policies}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API}/nodes/{name}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return name, r.json()["id"]


def view(node):
    r = requests.get(f"{URL}/nodes/{node}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def listing(**params):
    r = requests.get(URL, headers=HEADERS, params=params, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def off():
    requests.put(URL, headers=HEADERS, json={"on": False}, timeout=10)
    yield
    requests.put(URL, headers=HEADERS, json={"on": False}, timeout=10)


def test_a_servers_inventory_says_what_it_has_and_what_happens():
    _, by_policy = server(4, "gpo")
    assert {k: view(by_policy)[k] for k in ("state", "value", "origin", "plan")} == {
        "state": "scheduled", "value": 4, "origin": "gpo", "plan": "policy"}
    _, right = server(7)
    assert view(right)["plan"] == "right"
    name, old_agent = server(3)
    assert view(old_agent)["plan"] == "agent_too_old"  # an agent that cannot set it
    found = listing(plan="agent_too_old", search=name)
    assert found["total"] == 1 and found["items"][0]["id"] == old_agent and found["fleet"]["on"] is False
    _, client = server(4, os_name="Microsoft Windows 11 Pro", build="26100.4000")
    assert view(client) is None
    assert requests.get(URL, headers=HEADERS, params={"plan": "x"}, timeout=10).status_code == 400


def test_only_with_the_number_seen_and_never_with_the_agents_key(off):
    count = listing()["counts"]["change"]["count"]
    r = requests.put(URL, headers=HEADERS, json={"on": True, "expected": count + 1}, timeout=10)
    assert r.status_code == 409 and r.json()["code"] == "preview_changed", r.text
    assert requests.put(URL, headers=HEADERS, json={"on": True}, timeout=10).status_code == 409
    assert requests.put(URL, headers=HEADERS, json={"on": "yes"}, timeout=10).status_code == 400
    assert requests.put(URL, headers=AGENT, json={"on": True, "expected": count}, timeout=10).status_code in (401, 403)
    assert listing()["fleet"]["on"] is False
    r = requests.put(URL, headers=HEADERS, json={"on": True, "expected": count}, timeout=10)
    assert r.status_code == 200 and r.json()["fleet"]["on"] is True and r.json()["fleet"]["by"], r.text
    audit = requests.get(f"{API}/audit", headers=HEADERS, params={"action": "au_options.fleet", "limit": 5}, timeout=10).json()["entries"]
    assert audit and json.loads(json.dumps(audit[0]["details"])), audit


def test_a_node_and_a_group_are_left_out(off):
    _, node = server(3)
    r = requests.put(f"{URL}/nodes/{node}", headers=HEADERS, json={"leftOut": True}, timeout=10)
    assert r.status_code == 200 and r.json()["data"]["plan"] == "left_out" and r.json()["data"]["ownLeftOut"] is True, r.text
    r = requests.put(f"{URL}/nodes/{node}", headers=HEADERS, json={"leftOut": False}, timeout=10)
    assert r.json()["data"]["plan"] == "agent_too_old"
    group = requests.post(f"{API}/groups", headers=HEADERS, json={"name": f"auo-{uuid.uuid4().hex[:8]}"}, timeout=10).json()["group"]["id"]
    assert requests.post(f"{API}/groups/{group}/members", headers=HEADERS, json={"nodeIds": [node]}, timeout=10).status_code == 200
    r = requests.put(f"{URL}/groups/{group}", headers=HEADERS, json={"leftOut": True}, timeout=10)
    assert r.status_code == 200 and r.json()["leftOut"] is True, r.text
    assert view(node)["plan"] == "left_out" and view(node)["ownLeftOut"] is False
    for path in (f"nodes/{uuid.uuid4()}", f"groups/{uuid.uuid4()}"):
        assert requests.put(f"{URL}/{path}", headers=HEADERS, json={"leftOut": True}, timeout=10).status_code == 404
    assert requests.put(f"{URL}/nodes/{node}", headers=AGENT, json={"leftOut": True}, timeout=10).status_code in (401, 403)
    requests.delete(f"{API}/groups/{group}", headers=HEADERS, timeout=10)


def test_nobody_starts_the_agents_job_by_hand():
    _, node = server(3)
    r = requests.post(f"{API}/jobs", headers=HEADERS, timeout=10, json={"name": "x", "targetType": "device", "targetId": node,
                      "commandType": "set_au_options", "commandData": {}})
    assert r.status_code == 400, r.text
