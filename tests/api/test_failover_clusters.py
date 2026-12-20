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
        "pools": {"ok": True, "items": [{"name": "S2D pool", "health": 1, "healthName": "Warning", "operationalStatus": ["Degraded"], "statusCodes": [3]}]},
        "virtualDisks": {"ok": False, "error": "ManagementException: Generic failure"},
        "disks": {"ok": True, "items": [
            {"name": f"s2c-{tag}", "total": 4, "healthy": 0, "warning": 4, "unhealthy": 0, "unknownHealth": 0, "maintenance": 4,
             "disks": [{"name": "Disk 20", "health": 1, "healthName": "Warning",
                        "operationalStatus": ["In Maintenance Mode"], "statusCodes": [53270], "maintenance": True}]}]},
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


def vm_role(name, owner):
    return {"name": name, "type": 111, "typeName": "Virtual machine", "isCore": False, "state": 0, "stateName": "Online",
            "ownerNode": owner, "preferredOwners": [], "resources": []}


def test_guest_cluster_links_both_ways():
    """A 2-node cluster whose nodes are VMs on a 3-node cluster: linked by UUID on both pages (VM role name = the guest
    node's Octofleet hostname, case-insensitive)"""
    tag = uuid.uuid4().hex[:6]
    host_cid, guest_cid, other_cid = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    ha, hb = f"node-a-{tag}", f"node-b-{tag}"
    ga, gb = f"guest-a-{tag}", f"guest-b-{tag}"
    roles = {"ok": True, "items": [vm_role(ga.upper(), ha), vm_role(gb, f"{hb}.example.test"), vm_role(f"vm-x-{tag}", ha)]}
    ha_id = push(ha, inventory(host_cid, f"cluster-1-{tag}", "2026-12-12T09:00:00Z", {"nodes": nodes_part([ha, hb]), "roles": roles}))
    hb_id = push(hb, inventory(host_cid, f"cluster-1-{tag}", "2026-12-12T09:00:00Z", {}))
    ga_id = push(ga, inventory(guest_cid, f"cluster-2-{tag}", "2026-12-12T09:00:00Z", {"nodes": nodes_part([ga, gb])}))
    gb_id = push(gb, inventory(guest_cid, f"cluster-2-{tag}", "2026-12-12T09:00:00Z", {}))
    # a cluster with no VM of these names is no host
    push(f"node-z-{tag}", inventory(other_cid, f"cluster-3-{tag}", "2026-12-12T09:00:00Z",
                                    {"roles": {"ok": True, "items": [vm_role(f"vm-y-{tag}", f"node-z-{tag}")]}}))

    guest = cluster(guest_cid)
    assert guest["guestClusters"] == []
    assert [h["clusterId"] for h in guest["hostClusters"]] == [host_cid]
    assert guest["hostClusters"][0]["name"] == f"cluster-1-{tag}"
    assert guest["hostClusters"][0]["nodes"] == [
        {"nodeId": ga_id, "hostname": ga, "host": ha, "hostNodeId": ha_id},
        {"nodeId": gb_id, "hostname": gb, "host": f"{hb}.example.test", "hostNodeId": hb_id}]

    host = cluster(host_cid)
    assert host["hostClusters"] == []
    assert [g["clusterId"] for g in host["guestClusters"]] == [guest_cid]
    assert [n["nodeId"] for n in host["guestClusters"][0]["nodes"]] == [ga_id, gb_id]
    assert cluster(other_cid)["guestClusters"] == [] and cluster(other_cid)["hostClusters"] == []

    # the VM moves to the other host: the next roles read says so
    roles["items"][0]["ownerNode"] = hb
    push(ha, inventory(host_cid, f"cluster-1-{tag}", "2026-12-12T09:30:00Z", {"roles": roles}))
    assert cluster(guest_cid)["hostClusters"][0]["nodes"][0]["hostNodeId"] == hb_id
    # a roles part that was not read keeps the VMs known before
    push(ha, inventory(host_cid, f"cluster-1-{tag}", "2026-12-12T09:40:00Z", {"roles": {"ok": False, "error": "timed out after 20 s"}}))
    assert [g["clusterId"] for g in cluster(host_cid)["guestClusters"]] == [guest_cid]


def s2d_parts(host, tag, problems):
    # C9-4: the codes with the names, as the agents send them (decided by the codes: 2 OK, 53270 = 0xD016 In Maintenance
    # Mode as the lab read it, 3 Degraded)
    disks = [{"name": "Disk 1", "serial": "SER-1", "health": 0, "healthName": "Healthy", "operationalStatus": ["OK"], "statusCodes": [2], "maintenance": False,
              "usage": "Auto-Select", "mediaType": "HDD", "bus": "SAS", "size": 4_000_000_000_000, "enclosure": 1, "slot": 1}]
    if problems:
        disks.append({"name": "Disk 2", "serial": "SER-2", "health": 1, "healthName": "Warning",
                      "operationalStatus": ["In Maintenance Mode"], "statusCodes": [53270], "maintenance": True, "usage": "Auto-Select"})
    return {
        "nodes": nodes_part([host, f"node-b-{tag}"], paused=[f"node-b-{tag}"] if problems else []),
        "roles": {"ok": True, "items": [{"name": "SDDC Group", "type": 123, "typeName": "Unknown (123)", "isCore": True, "state": 0}]},
        "virtualDisks": {"ok": True, "items": [{"name": "Volume1", "health": 1 if problems else 0, "healthName": "Warning" if problems else "Healthy",
                                                "operationalStatus": ["Degraded"] if problems else ["OK"], "statusCodes": [3] if problems else [2]}]},
        "disks": {"ok": True, "items": [{"name": host, "total": len(disks), "healthy": 1, "warning": 1 if problems else 0, "unhealthy": 0,
                                         "unknownHealth": 0, "maintenance": 1 if problems else 0, "disks": disks}]},
        "jobs": {"ok": True, "items": [{"name": "Volume1-Repair", "state": 4, "stateName": "Running", "running": True, "percent": 45}]
                 if problems else []},
    }


def test_readiness_disk_order_and_group_types():
    cid = str(uuid.uuid4())
    tag = uuid.uuid4().hex[:6]
    host = f"node-a-{tag}"
    push(host, inventory(cid, f"cluster-1-{tag}", "2026-12-12T09:00:00Z", s2d_parts(host, tag, True), s2d=True))
    c = cluster(cid)
    assert c["readiness"]["ready"] is False
    assert [r["code"] for r in c["readiness"]["reasons"]] == [
        "nodeNotUp", "virtualDiskNotHealthy", "storageJob", "disksInMaintenance", "disksNotHealthy"]
    disks = c["parts"]["disks"]["items"][0]["disks"]
    assert [d["name"] for d in disks] == ["Disk 2", "Disk 1"], "problems first"
    assert disks[1]["bus"] == "SAS" and disks[1]["slot"] == 1 and disks[1]["size"] == 4_000_000_000_000
    assert c["parts"]["roles"]["items"][0]["typeName"] == "Core SDDC"

    push(host, inventory(cid, f"cluster-1-{tag}", "2026-12-12T09:30:00Z", s2d_parts(host, tag, False), s2d=True))
    assert cluster(cid)["readiness"] == {"ready": True, "reasons": []}
    # a cluster without S2D has no readiness line
    other = str(uuid.uuid4())
    push(f"node-f-{tag}", inventory(other, f"cluster-f-{tag}", "2026-12-12T09:00:00Z", {"nodes": nodes_part([f"node-f-{tag}"])}))
    assert cluster(other)["readiness"] is None


def test_access_points_and_shared_vhdx():
    cid = str(uuid.uuid4())
    tag = uuid.uuid4().hex[:6]
    host = f"node-a-{tag}"

    def res(name, type_, **extra):
        return {"name": name, "type": type_, "state": 2, "stateName": "Online", **extra}

    roles = {"ok": True, "ms": 20, "items": [
        {"name": "Cluster Group", "type": 1, "typeName": "Core cluster", "isCore": True, "state": 0, "resources": [
            res("Cluster Name", "Network Name", dnsName=f"cluster-3-{tag}"),
            res("Cluster IPv6 Address", "IPv6 Address", address="fd00::10", prefixLength=64, ipv6=True),
            res("Cluster IP Address", "IP Address", address="10.20.0.10", prefixLength=24, subnetMask="255.255.255.0",
                dhcp=True, ipv6=False)]},
        {"name": "fs-1", "type": 100, "typeName": "File server", "isCore": False, "state": 0, "ownerNode": host, "resources": [
            res("fs-1", "Network Name", dnsName="fs-1"),
            res("IP Address 10.20.0.31", "IP Address", address="10.20.0.31", prefixLength=24, dhcp=False, ipv6=False),
            res("Cluster Disk 1", "Physical Disk", size=25_178_514_669_568, model="Msft Virtual Disk", virtualDisk=True)]},
        {"name": "vm-1", "type": 111, "typeName": "Virtual machine", "isCore": False, "state": 0,
         "resources": [res("Virtual Machine vm-1", "Virtual Machine")]}]}
    push(host, inventory(cid, f"cluster-3-{tag}", "2026-12-12T09:00:00Z", {"nodes": nodes_part([host]), "roles": roles}))
    c = cluster(cid)
    assert c["access"]["names"] == [f"cluster-3-{tag}"]
    assert [(a["address"], a["prefixLength"], a["ipv6"], a["dhcp"]) for a in c["access"]["addresses"]] == [
        ("10.20.0.10", 24, False, True), ("fd00::10", 64, True, None)], "IPv4 first, IPv6 and DHCP marked"
    by = {r["name"]: r for r in c["parts"]["roles"]["items"]}
    assert by["fs-1"]["accessPoint"]["names"] == ["fs-1"]
    assert by["fs-1"]["accessPoint"]["addresses"][0]["address"] == "10.20.0.31"
    assert by["vm-1"]["accessPoint"] is None, "a VM role has no access point"
    disk = [r for r in by["fs-1"]["resources"] if r["type"] == "Physical Disk"][0]
    assert (disk["model"], disk["virtualDisk"], disk["size"]) == ("Msft Virtual Disk", True, 25_178_514_669_568)
    # the list stays without items (one row per cluster)
    r = requests.get(f"{API_URL}/api/v1/clusters", headers=HEADERS, params={"search": f"cluster-3-{tag}"}, timeout=10)
    assert r.status_code == 200, r.text
    row = [x for x in r.json()["clusters"] if x["id"] == cid][0]
    assert "items" not in row["parts"]["roles"]


def hardware(host):
    r = requests.get(f"{API_URL}/api/v1/inventory/hardware/{host}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_pool_disks_on_the_node_page():
    """Win32_DiskDrive hides the disks a storage pool claimed: the node's hardware lists its own pool disks from the
    cluster inventory (the storage node group named like the node), with the cluster by UUID"""
    cid = str(uuid.uuid4())
    tag = uuid.uuid4().hex[:6]
    host, other = f"node-a-{tag}", f"node-b-{tag}"
    parts = s2d_parts(host, tag, True)
    # the other node's group (in FQDN form, upper case) and the group no node could be told for
    parts["disks"]["items"] += [
        {"name": f"{other.upper()}.example.test", "total": 1, "healthy": 1, "warning": 0, "unhealthy": 0, "unknownHealth": 0,
         "maintenance": 0, "disks": [{"name": "Disk 9", "serial": "SER-9", "health": 0, "healthName": "Healthy",
                                      "operationalStatus": ["OK"], "statusCodes": [2], "maintenance": False, "mediaType": "SSD", "bus": "NVMe"}]},
        {"name": None, "total": 1, "healthy": 1, "warning": 0, "unhealthy": 0, "unknownHealth": 0, "maintenance": 0, "disks": []}]
    for name in (host, other):
        r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30, json={
            "hostname": name, "nodeId": name,
            "hardware": {"cpu": {"name": "Test CPU", "cores": 2}, "disks": {"physical": [{"deviceId": "\\\\.\\PHYSICALDRIVE0", "model": "BOOT SSD", "sizeGB": 480}]}},
            "system": {"os": WINDOWS, "cluster": inventory(cid, f"s2d-{tag}", "2026-12-12T09:00:00Z", parts, s2d=True)}})
        assert r.status_code == 200, r.text

    pool = hardware(host)["poolDisks"]
    assert pool["clusterId"] == cid and pool["cluster"] == f"s2d-{tag}"
    assert pool["total"] == 2
    assert [d["name"] for d in pool["disks"]] == ["Disk 2", "Disk 1"], "problems first"
    assert (pool["disks"][1]["mediaType"], pool["disks"][1]["bus"], pool["disks"][1]["size"]) == ("HDD", "SAS", 4_000_000_000_000)
    assert pool["disks"][0]["healthName"] == "Warning" and pool["disks"][0]["maintenance"] is True
    # the other node: its group in FQDN form, any case
    assert [d["name"] for d in hardware(other)["poolDisks"]["disks"]] == ["Disk 9"]
    # the boot disk stays where it was
    assert hardware(host)["disks"]["physical"][0]["model"] == "BOOT SSD"


def test_no_pool_disks_without_a_cluster_or_a_group():
    tag = uuid.uuid4().hex[:6]
    plain = f"plain-{tag}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30, json={
        "hostname": plain, "nodeId": plain, "hardware": {"cpu": {"name": "Test CPU", "cores": 2}}, "system": {"os": WINDOWS}})
    assert r.status_code == 200, r.text
    assert hardware(plain)["poolDisks"] is None
    # a file server cluster (no S2D, no disks part)
    host = f"fs-{tag}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30, json={
        "hostname": host, "nodeId": host, "hardware": {"cpu": {"name": "Test CPU", "cores": 2}},
        "system": {"os": WINDOWS, "cluster": inventory(str(uuid.uuid4()), f"fs-{tag}", "2026-12-12T09:00:00Z",
                                                       {"nodes": nodes_part([host])})}})
    assert r.status_code == 200, r.text
    assert hardware(host)["poolDisks"] is None
