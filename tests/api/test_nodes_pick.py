"""The node picker: GET /api/v1/nodes/pick searches on the server (every word in hostname or node ID), returns
at most `limit` (<= 50) with how many matched and the number of all nodes; `id` finds one node by UUID,
node ID or hostname. The New job dialog uses it instead of loading every node."""
import os
import uuid

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}


def make_node(hostname):
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "hardware": {"cpu": {"name": "Test CPU", "cores": 2}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def pick(**params):
    r = requests.get(f"{API_URL}/api/v1/nodes/pick", headers=HEADERS, params=params, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def test_search_by_words_limit_and_counts():
    tag = uuid.uuid4().hex[:6]
    names = [f"pick{tag}-web-{i:02d}" for i in range(3)] + [f"pick{tag}-db-01", f"pick{tag}_x%y"]
    for n in names:
        make_node(n)
    total = pick(limit=1)["total"]
    assert total >= 5
    web = pick(q=f"pick{tag} web")                       # every word must match, any order
    assert [n["hostname"] for n in web["nodes"]] == sorted(names[:3]) and web["matched"] == 3
    assert {"id", "node_id", "hostname", "os_name"} <= set(web["nodes"][0])
    two = pick(q=f"web pick{tag}", limit=2)
    assert len(two["nodes"]) == 2 and two["matched"] == 3 and two["total"] == total
    # LIKE wildcards are text: "_x%" finds only the node that has them
    assert [n["hostname"] for n in pick(q=f"pick{tag}_x%")["nodes"]] == [names[4]]
    assert pick(q="nothing-matches-" + tag)["nodes"] == []
    assert len(pick(limit=500)["nodes"]) <= 50              # capped


def test_one_node_by_uuid_node_id_or_hostname():
    name = f"pickone-{uuid.uuid4().hex[:6]}"
    node = make_node(name)
    uid = node.get("id") or node.get("uuid")
    for key in (uid, name, name.upper()):
        found = pick(id=key)["nodes"]
        assert [n["hostname"] for n in found] == [name], key
    assert "last_seen" in pick(id=name)["nodes"][0]
    assert pick(id="no-such-node-" + name)["nodes"] == []


def test_paging_and_leaving_out_a_groups_members():
    """A group's Add devices pages through the matches and leaves out the group's own members (the dialog loaded
    every node and filtered in the browser)."""
    tag = uuid.uuid4().hex[:6]
    names = [f"pickpg{tag}-{i:02d}" for i in range(5)]
    nodes = [make_node(n) for n in names]
    first, rest = pick(q=f"pickpg{tag}", limit=2), pick(q=f"pickpg{tag}", limit=2, offset=2)
    assert [n["hostname"] for n in first["nodes"]] == names[:2] and first["matched"] == 5
    assert [n["hostname"] for n in rest["nodes"]] == names[2:4] and rest["matched"] == 5
    assert "last_seen" in first["nodes"][0]
    past = pick(q=f"pickpg{tag}", limit=2, offset=10)
    assert past["nodes"] == [] and past["matched"] == 5      # past the end: still the count
    r = requests.post(f"{API_URL}/api/v1/groups", headers=HEADERS, timeout=10, json={"name": f"pickpg-{tag}"})
    assert r.status_code in (200, 201), r.text
    gid = r.json()["group"]["id"]
    try:
        r = requests.post(f"{API_URL}/api/v1/groups/{gid}/members", headers=HEADERS, timeout=10,
                          json={"nodeIds": [nodes[0]["id"], nodes[3]["id"]]})
        assert r.status_code == 200, r.text
        left = pick(q=f"pickpg{tag}", exclude_group=gid)
        assert [n["hostname"] for n in left["nodes"]] == [names[1], names[2], names[4]] and left["matched"] == 3
    finally:
        requests.delete(f"{API_URL}/api/v1/groups/{gid}/members", headers=HEADERS, timeout=10,
                        json={"nodeIds": [nodes[0]["id"], nodes[3]["id"]]})
        requests.delete(f"{API_URL}/api/v1/groups/{gid}", headers=HEADERS, timeout=10)
    r = requests.get(f"{API_URL}/api/v1/nodes/pick", headers=HEADERS, params={"exclude_group": "x"}, timeout=10)
    assert r.status_code == 400
