"""Failover clusters, read-only (cluster_inventory): two nodes' reports make one cluster keyed by its unique Id, the
newest read wins per part, roles with owner, preferred owners and failback, unknown parts shown as unknown, the list
and the detail, the node page's link."""
import os
import uuid

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
TOKEN = os.getenv("TEST_ADMIN_TOKEN", "")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
AGENT = {"X-API-Key": API_KEY or "", "Content-Type": "application/json"}
WINDOWS = {"name": "Microsoft Windows Server 2025 Datacenter"}


def inventory(cid, name, read_at, parts, s2d=False):
    return {"member": True, "state": "member", "name": name, "nodes": [], "s2d": s2d, "error": None,
            "inventory": {"id": cid, "idSource": "wmi", "name": name, "s2d": s2d, "readAt": read_at, "parts": parts}}


def push(hostname, cluster):
    assert API_KEY, "INVENTORY_API_KEY must be set"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "system": {"os": WINDOWS, "cluster": cluster}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def cluster(cid):
    r = requests.get(f"{API_URL}/api/v1/clusters/{cid}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def nodes_part(names, paused=()):
    return {"ok": True, "ms": 10, "items": [{"name": n, "state": 2 if n in paused else 0,
                                              "stateName": "Paused" if n in paused else "Up"} for n in names]}


def roles_part(owner):
    return {"ok": True, "ms": 20, "items": [
        {"name": "FS-DATA", "type": 100, "typeName": "File server", "isCore": False, "state": 0, "stateName": "Online",
         "ownerNode": owner, "preferredOwners": [], "autoFailback": True, "failbackWindowStart": 22,
         "failbackWindowEnd": 5, "priority": 3000, "antiAffinityClassNames": [],
         "resources": [{"name": "FS-DATA", "type": "Network Name", "state": 2, "stateName": "Online"}]}]}


def test_two_nodes_make_one_cluster_and_the_newest_part_wins():
    cid = str(uuid.uuid4())
    tag = uuid.uuid4().hex[:6]
    n1, n2 = f"fsa-{tag}", f"fsb-{tag}"
    roles = roles_part(n2)
    roles["items"][0]["preferredOwners"] = [n1, n2]
    id1 = push(n1, inventory(cid, f"FSCLU-{tag}", "2026-12-12T09:00:00Z",
                             {"nodes": nodes_part([n1, n2]), "roles": roles,
                              "csvs": {"ok": False, "error": "timed out after 20 s", "ms": 20000}}))
    id2 = push(n2, inventory(cid, f"FSCLU-{tag}", "2026-12-12T09:10:00Z",
                             {"nodes": nodes_part([n1, n2], paused=[n1])}))
    # an older read of node 1 arriving later: its nodes part loses against node 2's newer one
    push(n1, inventory(cid, f"FSCLU-{tag}", "2026-12-12T09:05:00Z", {"nodes": nodes_part([n1, n2])}))

    c = cluster(cid)
    assert c["name"] == f"FSCLU-{tag}"
    assert sorted(m["nodeId"] for m in c["members"]) == sorted([id1, id2])
    nodes = c["parts"]["nodes"]
    assert nodes["state"] == "read"
    assert nodes["nodeId"] == id2 and nodes["at"].startswith("2026-12-12T09:10:00")
    assert {n["name"]: n["stateName"] for n in nodes["items"]} == {n1: "Paused", n2: "Up"}
    assert {n["name"]: n["nodeId"] for n in nodes["items"]} == {n1: id1, n2: id2}
    # roles: only node 1 read them - kept with its time
    role = c["parts"]["roles"]["items"][0]
    assert c["parts"]["roles"]["nodeId"] == id1 and c["parts"]["roles"]["at"].startswith("2026-12-12T09:00:00")
    assert role["ownerNode"] == n2 and role["preferredOwners"] == [n1, n2] and role["offPreferred"] is True
    assert role["autoFailback"] is True and (role["failbackWindowStart"], role["failbackWindowEnd"]) == (22, 5)
    assert role["resources"][0]["type"] == "Network Name"
    # a part that was not read: unknown with the reason, no items
    csvs = c["parts"]["csvs"]
    assert csvs["state"] == "unknown" and csvs["error"] == "timed out after 20 s" and "items" not in csvs
    assert c["parts"]["pools"]["state"] == "not_s2d"

    # a newer roles read wins
    push(n2, inventory(cid, f"FSCLU-{tag}", "2026-12-12T09:20:00Z", {"roles": roles_part(n1)}))
    c = cluster(cid)
    assert c["parts"]["roles"]["items"][0]["ownerNode"] == n1
    assert c["parts"]["roles"]["items"][0]["offPreferred"] is False
    assert c["parts"]["nodes"]["nodeId"] == id2


def test_s2d_health_unknown_storage_part_and_list():
    cid = str(uuid.uuid4())
    tag = uuid.uuid4().hex[:6]
    host = f"s2a-{tag}"
    parts = {
        "nodes": nodes_part([host, f"s2b-{tag}", f"s2c-{tag}"], paused=[f"s2c-{tag}"]),
        "roles": {"ok": True, "items": []},
        "csvs": {"ok": True, "items": [{"name": "Cluster Virtual Disk (Volume1)", "faultState": 0, "faultStateName": "No faults",
                                        "ownerNode": host, "state": 2, "stateName": "Online"}]},
        "pools": {"ok": True, "items": [{"name": "S2D pool", "health": 1, "healthName": "Warning", "operationalStatus": ["Degraded"]}]},
        "virtualDisks": {"ok": False, "error": "ManagementException: Generic failure"},
        "disks": {"ok": True, "items": [
            {"name": f"s2c-{tag}", "total": 4, "healthy": 0, "warning": 4, "unhealthy": 0, "unknownHealth": 0, "maintenance": 4,
             "disks": [{"name": "Disk 20", "health": 1, "healthName": "Warning",
                        "operationalStatus": ["In Maintenance Mode"], "maintenance": True}]}]},
        "jobs": {"ok": True, "items": [{"name": "Volume1-Repair", "state": 4, "stateName": "Running", "running": True, "percent": 45}]},
    }
    node_id = push(host, inventory(cid, f"S2DCLU-{tag}", "2026-12-12T09:00:00Z", parts, s2d=True))
    c = cluster(cid)
    assert c["s2d"] is True
    assert c["parts"]["pools"]["items"][0]["healthName"] == "Warning"
    assert c["parts"]["virtualDisks"]["state"] == "unknown"
    assert c["parts"]["disks"]["summary"]["maintenance"] == 4
    assert c["parts"]["jobs"]["items"][0]["percent"] == 45

    r = requests.get(f"{API_URL}/api/v1/clusters", headers=HEADERS, timeout=10, params={"search": f"S2DCLU-{tag}"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 1
    row = body["clusters"][0]
    assert row["id"] == cid and row["members"] == 1
    assert row["parts"]["disks"]["summary"]["maintenance"] == 4 and "items" not in row["parts"]["disks"]
    assert row["parts"]["nodes"]["summary"]["paused"] == 1
    assert row["parts"]["virtualDisks"]["state"] == "unknown"

    # the node page's cluster line links to the cluster
    r = requests.get(f"{API_URL}/api/v1/inventory/system/{node_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["cluster"]["clusterId"] == cid


def test_a_report_without_inventory_keeps_the_link():
    cid = str(uuid.uuid4())
    host = f"keep-{uuid.uuid4().hex[:6]}"
    node_id = push(host, inventory(cid, "KEEP", "2026-12-12T09:00:00Z", {"nodes": nodes_part([host])}))
    push(host, {"member": True, "state": "member", "name": "KEEP", "nodes": [host], "s2d": False, "error": None})
    r = requests.get(f"{API_URL}/api/v1/inventory/system/{node_id}", headers=HEADERS, timeout=10)
    assert r.json()["data"]["cluster"]["clusterId"] == cid
    assert cluster(cid)["parts"]["nodes"]["state"] == "read"


def test_a_node_that_left_the_cluster_is_no_member():
    cid = str(uuid.uuid4())
    host = f"lv-{uuid.uuid4().hex[:6]}"
    push(host, inventory(cid, "LEAVE", "2026-12-12T09:00:00Z", {"nodes": nodes_part([host])}))
    assert len(cluster(cid)["members"]) == 1
    push(host, {"member": False, "state": "none", "name": None, "nodes": [], "s2d": None, "error": None})
    assert cluster(cid)["members"] == []


def test_unknown_cluster():
    for key in (str(uuid.uuid4()), "not-a-uuid"):
        r = requests.get(f"{API_URL}/api/v1/clusters/{key}", headers=HEADERS, timeout=10)
        assert r.status_code == 404, r.text
