"""Failover clusters (read-only): the agent's cluster.inventory cleaned per part, the cluster key, the console views."""
import json
import unittest
import uuid
from datetime import datetime, timedelta, timezone

import cluster_guard
import cluster_inventory as ci

NOW = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
CID = "6f1c2a10-1111-4b2b-9c3d-0a1b2c3d4e5f"
NODE = "11111111-2222-3333-4444-555555555555"
CID2 = "0b7d4b1e-2222-4c3c-8d4e-1f2e3d4c5b6a"
NODE2 = "22222222-3333-4444-5555-666666666666"


def fs_inventory(**over):
    inv = {
        "id": CID, "idSource": "wmi", "name": "FSCLU", "fqdn": "FSCLU.example.test", "s2d": False,
        "readAt": "2026-12-12T09:30:00.000Z",
        "parts": {
            "nodes": {"ok": True, "ms": 12, "items": [
                {"name": "FSN1", "state": 2, "stateName": "Paused", "drain": 2, "drainName": "Completed"},
                {"name": "FSN2", "state": 0, "stateName": "Up"}]},
            "roles": {"ok": True, "ms": 30, "items": [
                {"name": "FS-DATA", "type": 100, "typeName": "File server", "isCore": False, "state": 0, "stateName": "Online",
                 "ownerNode": "FSN2", "preferredOwners": ["FSN1", "FSN2"], "autoFailback": True,
                 "failbackWindowStart": 22, "failbackWindowEnd": 5, "priority": 3000, "antiAffinityClassNames": [],
                 "resources": [{"name": "FS-DATA", "type": "Network Name", "state": 2, "stateName": "Online"}]},
                {"name": "Cluster Group", "type": 1, "isCore": True, "state": 0, "ownerNode": "FSN2", "preferredOwners": []}]},
            "csvs": {"ok": False, "error": "timed out after 20 s", "ms": 20000},
        },
    }
    inv.update(over)
    return inv


class NormalizeTests(unittest.TestCase):
    def test_parts_cleaned_and_stamped(self):
        n = ci.normalize(fs_inventory(), NODE, "FSN1", NOW)
        self.assertEqual(n["id"], uuid.UUID(CID))
        self.assertEqual(n["id_source"], "wmi")
        self.assertEqual(n["at"], datetime(2026, 12, 12, 9, 30, tzinfo=timezone.utc))
        roles = n["parts"]["roles"]
        self.assertTrue(roles["ok"])
        self.assertEqual(roles["nodeId"], NODE)
        self.assertEqual(roles["node"], "FSN1")
        self.assertEqual(roles["items"][0]["preferredOwners"], ["FSN1", "FSN2"])
        self.assertIs(roles["items"][0]["autoFailback"], True)
        self.assertEqual(roles["items"][0]["failbackWindowStart"], 22)
        self.assertEqual(roles["summary"], {"total": 1, "offPreferred": 1, "notOnline": 0})
        self.assertEqual(n["parts"]["nodes"]["summary"], {"total": 2, "up": 1, "paused": 1, "down": 0})

    def test_unknown_part_keeps_the_reason_and_no_items(self):
        csvs = ci.normalize(fs_inventory(), NODE, "FSN1", NOW)["parts"]["csvs"]
        self.assertFalse(csvs["ok"])
        self.assertEqual(csvs["error"], "timed out after 20 s")
        self.assertNotIn("items", csvs)
        self.assertNotIn("summary", csvs)

    def test_a_part_that_says_nothing_is_unknown(self):
        inv = fs_inventory()
        inv["parts"]["nodes"] = {"items": [{"name": "X"}]}
        part = ci.normalize(inv, NODE, None, NOW)["parts"]["nodes"]
        self.assertFalse(part["ok"])
        self.assertEqual(part["error"], "not read")

    def test_unknown_fields_and_bad_types_dropped(self):
        inv = fs_inventory()
        inv["parts"]["roles"]["items"][0].update({"ownerNode": 5, "priority": "high", "secret": "x",
                                                  "preferredOwners": ["A", 3, "B\x00"]})
        role = ci.normalize(inv, NODE, None, NOW)["parts"]["roles"]["items"][0]
        self.assertNotIn("secret", role)
        self.assertIsNone(role["ownerNode"])
        self.assertIsNone(role["priority"])
        self.assertEqual(role["preferredOwners"], ["A", "B"])

    def test_preferred_owners_unknown_stays_null(self):
        inv = fs_inventory()
        inv["parts"]["roles"]["items"][0]["preferredOwners"] = None
        role = ci.normalize(inv, NODE, None, NOW)["parts"]["roles"]["items"][0]
        self.assertIsNone(role["preferredOwners"])
        self.assertFalse(ci.off_preferred(role))

    def test_read_time_never_after_the_server_clock(self):
        n = ci.normalize(fs_inventory(readAt="2030-01-01T00:00:00Z"), NODE, None, NOW)
        self.assertEqual(n["at"], NOW)
        self.assertEqual(ci.normalize(fs_inventory(readAt="garbage"), NODE, None, NOW)["at"], NOW)

    def test_key_without_id_from_the_name(self):
        n = ci.normalize(fs_inventory(id=None, idSource=None), NODE, None, NOW)
        self.assertEqual(n["id_source"], "name")
        self.assertEqual(n["id"], ci.normalize(fs_inventory(id="bad", fqdn="fsclu.EXAMPLE.test"), NODE, None, NOW)["id"])
        self.assertIsNone(ci.normalize(fs_inventory(id=None, name=None, fqdn=None), NODE, None, NOW))
        self.assertIsNone(ci.normalize("x", NODE, None, NOW))

    def test_s2d_storage_parts(self):
        inv = fs_inventory(s2d=True)
        inv["parts"].update({
            "pools": {"ok": True, "items": [{"name": "S2D on X", "health": 1, "healthName": "Warning",
                                             "operationalStatus": ["Degraded"], "size": 48_000_000_000_000}]},
            "disks": {"ok": True, "items": [
                {"name": "S2N1", "total": 4, "healthy": 4, "warning": 0, "unhealthy": 0, "unknownHealth": 0, "maintenance": 0, "disks": []},
                {"name": "S2N3", "total": 4, "healthy": 0, "warning": 4, "unhealthy": 0, "unknownHealth": 0, "maintenance": 4,
                 "disks": [{"name": "Disk 20", "health": 1, "operationalStatus": ["In Maintenance Mode"], "maintenance": True}]},
                {"name": None, "total": 1, "healthy": 1, "warning": 0, "unhealthy": 0, "unknownHealth": 0, "maintenance": 0, "disks": []}]},
            "jobs": {"ok": True, "items": [{"name": "Volume1-Repair", "state": 4, "stateName": "Running", "running": True, "percent": 45}]},
            "virtualDisks": {"ok": False, "error": "Access denied"},
        })
        parts = ci.normalize(inv, NODE, None, NOW)["parts"]
        self.assertEqual(parts["pools"]["items"][0]["size"], 48_000_000_000_000)
        self.assertEqual(parts["pools"]["summary"], {"total": 1, "health": 1})
        self.assertEqual(parts["disks"]["summary"], {"total": 9, "maintenance": 4, "notHealthy": 4})
        self.assertEqual(len(parts["disks"]["items"]), 3, "the group without a node is kept")
        self.assertEqual(parts["jobs"]["summary"], {"total": 1, "running": 1})
        self.assertFalse(parts["virtualDisks"]["ok"])

    def test_worst_health(self):
        self.assertEqual(ci.worst_health([0, 1, 0]), 1)
        self.assertEqual(ci.worst_health([0, 5]), 5)
        self.assertEqual(ci.worst_health([5, 2]), 2)
        self.assertIsNone(ci.worst_health([]))


class ViewTests(unittest.TestCase):
    def row(self, parts, s2d=False, members=None):
        return {"id": uuid.UUID(CID), "name": "FSCLU", "fqdn": None, "s2d": s2d, "id_source": "wmi", "reported_at": NOW,
                "first_seen": NOW - timedelta(days=1), "parts": json.dumps(parts), "members": json.dumps(members or []),
                "total": 1, "run_id": None, "global_kill": None, "cluster_kill": None}

    def test_detail_marks_and_links(self):
        parts = ci.normalize(fs_inventory(), NODE, "FSN1", NOW)["parts"]
        d = ci.detail(self.row(parts, members=[{"nodeId": NODE, "hostname": "fsn1.example.test", "seenAt": "x"}]))
        self.assertEqual(d["parts"]["roles"]["state"], "read")
        data = d["parts"]["roles"]["items"][0]
        self.assertTrue(data["offPreferred"])
        self.assertFalse(d["parts"]["roles"]["items"][1]["offPreferred"])
        nodes = {n["name"]: n["nodeId"] for n in d["parts"]["nodes"]["items"]}
        self.assertEqual(nodes, {"FSN1": NODE, "FSN2": None})
        self.assertEqual(d["parts"]["csvs"]["state"], "unknown")
        self.assertEqual(d["parts"]["csvs"]["error"], "timed out after 20 s")
        self.assertEqual(d["parts"]["pools"]["state"], "not_s2d")
        self.assertEqual(d["parts"]["roles"]["at"], "2026-12-12T09:30:00+00:00")

    def test_access_points(self):
        roles = [
            {"name": "Cluster Group", "type": 1, "isCore": True, "state": 0, "resources": [
                {"name": "Cluster Name", "type": "Network Name", "state": 2, "dnsName": "gclu"},
                {"name": "Cluster IP Address fd00::10", "type": "IPv6 Address", "state": 2, "stateName": "Online",
                 "address": "fd00::10", "prefixLength": 64, "ipv6": True},
                {"name": "Cluster IP Address", "type": "IP Address", "state": 2, "stateName": "Online", "address": "10.20.0.10",
                 "prefixLength": 24, "subnetMask": "255.255.255.0", "dhcp": False, "ipv6": False}]},
            {"name": "fs-2", "type": 100, "isCore": False, "state": 0, "resources": [
                {"name": "fs-2", "type": "Network Name", "state": 2},
                {"name": "IP Address 10.20.0.31", "type": "IP Address", "state": 2, "address": "10.20.0.31", "prefixLength": 22,
                 "dhcp": True, "ipv6": False, "bogus": 1},
                {"name": "Cluster Disk 1", "type": "Physical Disk", "state": 2, "size": 25_178_514_669_568,
                 "model": "Msft Virtual Disk", "virtualDisk": True}]},
            {"name": "vm-7", "type": 111, "isCore": False, "state": 0, "resources": [
                {"name": "Virtual Machine vm-7", "type": "Virtual Machine", "state": 2}]},
            {"name": "app-1", "type": 107, "isCore": False, "state": 0, "resources": []}]
        parts = ci.normalize(fs_inventory(parts={"roles": {"ok": True, "items": roles}}), NODE, "FSN1", NOW)["parts"]
        disk = parts["roles"]["items"][1]["resources"][2]
        self.assertEqual((disk["model"], disk["virtualDisk"], disk["address"]), ("Msft Virtual Disk", True, None))
        self.assertNotIn("bogus", parts["roles"]["items"][1]["resources"][1])
        d = ci.detail(self.row(parts))
        self.assertEqual(d["access"]["names"], ["gclu"])
        self.assertEqual([(a["address"], a["prefixLength"], a["ipv6"], a["dhcp"]) for a in d["access"]["addresses"]],
                         [("10.20.0.10", 24, False, False), ("fd00::10", 64, True, None)])
        by = {r["name"]: r["accessPoint"] for r in d["parts"]["roles"]["items"]}
        self.assertEqual(by["fs-2"]["names"], ["fs-2"])
        self.assertEqual(by["fs-2"]["addresses"][0]["address"], "10.20.0.31")
        self.assertIs(by["fs-2"]["addresses"][0]["dhcp"], True)
        self.assertIsNone(by["vm-7"])
        self.assertIsNone(by["app-1"])
        # an older agent (no private properties): names from the resource names, no addresses, nothing invented
        old = ci.detail(self.row(ci.normalize(fs_inventory(), NODE, "FSN1", NOW)["parts"]))
        self.assertEqual(old["parts"]["roles"]["items"][0]["accessPoint"], {"names": ["FS-DATA"], "addresses": []})
        self.assertIsNone(old["access"])

    def test_storage_missing_when_s2d_but_never_reported(self):
        d = ci.detail(self.row({}, s2d=True))
        self.assertEqual(d["parts"]["pools"]["state"], "missing")
        self.assertEqual(d["parts"]["nodes"]["state"], "missing")

    def test_list_row_has_no_items(self):
        parts = ci.normalize(fs_inventory(), NODE, "FSN1", NOW)["parts"]
        stripped = {k: {kk: vv for kk, vv in v.items() if kk != "items"} for k, v in parts.items()}
        r = ci.list_row({**self.row(stripped), "members": 2})
        self.assertNotIn("items", r["parts"]["roles"])
        self.assertEqual(r["parts"]["roles"]["summary"]["offPreferred"], 1)
        self.assertEqual(r["members"], 2)

    def test_guard_view_carries_the_cluster_page(self):
        stored = cluster_guard.from_inventory({"member": True, "state": "member", "name": "FSCLU"}, None)
        stored["clusterId"] = CID
        self.assertEqual(cluster_guard.view(stored)["clusterId"], CID)
        self.assertIsNone(cluster_guard.view(cluster_guard.from_inventory(
            {"member": True, "state": "member", "name": "FSCLU"}, None))["clusterId"])


class FixTests(unittest.TestCase):
    """After the first real test: group types 123/124, a node's disks problems first, readiness, guest cluster links
    (fixtures: "cluster-1" with nodes node-a/b/c)"""

    def s2d_view(self, nodes=(0, 0, 0), vdisk=(0, ["OK"]), jobs=(), maintenance=0, not_healthy=0, skip=(), faults=None):
        # as agents send them: the codes with the names (the backend decides by the codes: 2 OK, 13 Lost Communication,
        # 53270 = 0xD016 In Maintenance Mode as the lab read it)
        disks = [{"name": "Disk 1", "health": 0, "operationalStatus": ["OK"], "statusCodes": [2], "maintenance": False},
                 {"name": "Disk 2", "health": 2, "operationalStatus": ["Lost Communication"], "statusCodes": [13], "maintenance": False},
                 {"name": "Disk 0", "health": 1 if maintenance else 0, "operationalStatus": ["In Maintenance Mode" if maintenance else "OK"],
                  "statusCodes": [53270 if maintenance else 2], "maintenance": bool(maintenance)}]
        inv = {"id": CID, "readAt": "2026-12-12T09:30:00Z", "s2d": True, "parts": {
            "nodes": {"ok": True, "items": [{"name": f"node-{c}", "state": st, "stateName": {0: "Up", 2: "Paused"}.get(st, "Down")}
                                            for c, st in zip("abc", nodes)]},
            "virtualDisks": {"ok": True, "items": [{"name": "Volume1", "health": vdisk[0], "healthName": {0: "Healthy", 1: "Warning"}[vdisk[0]],
                                                    "operationalStatus": vdisk[1],
                                                    "statusCodes": [{"OK": 2, "Degraded": 3}[x] for x in vdisk[1]]}]},
            "jobs": {"ok": True, "items": [{"name": j, "state": 4, "stateName": "Running", "running": True, "percent": 45} for j in jobs]},
            "disks": {"ok": True, "items": [{"name": "node-a", "total": 3, "healthy": 1, "warning": not_healthy, "unhealthy": 0,
                                             "unknownHealth": 0, "maintenance": maintenance, "disks": disks}]},
        }}
        if faults is not None:
            inv["parts"]["faults"] = {"ok": True, "items": faults}
        for name in skip:
            inv["parts"][name] = {"ok": False, "error": "timed out after 20 s"}
        parts = ci.normalize(inv, NODE, "node-a", NOW)["parts"]
        return ci.detail({"id": uuid.UUID(CID), "name": "cluster-1", "fqdn": None, "s2d": True, "id_source": "wmi",
                          "reported_at": NOW, "first_seen": NOW, "parts": json.dumps(parts), "members": "[]"})

    def test_group_types_of_an_older_agent(self):
        inv = {"id": CID, "readAt": "2026-12-12T09:30:00Z", "parts": {"roles": {"ok": True, "items": [
            {"name": "SDDC Group", "type": 123, "typeName": "Unknown (123)", "isCore": True},
            {"name": "User Manager Group", "type": 124, "typeName": "Unknown (124)", "isCore": False},
            {"name": "role-x", "type": 130, "typeName": "Unknown (130)", "isCore": False}]}}}
        names = {r["name"]: r["typeName"] for r in ci.normalize(inv, NODE, None, NOW)["parts"]["roles"]["items"]}
        self.assertEqual(names, {"SDDC Group": "Core SDDC", "User Manager Group": "User manager", "role-x": "Unknown (130)"})

    def test_disks_problems_first_with_new_fields(self):
        d = self.s2d_view(maintenance=1, not_healthy=2)
        disks = d["parts"]["disks"]["items"][0]["disks"]
        self.assertEqual([x["name"] for x in disks], ["Disk 0", "Disk 2", "Disk 1"])
        self.assertIn("bus", disks[0])
        self.assertIn("slot", disks[0])

    def test_ready(self):
        r = self.s2d_view()["readiness"]
        self.assertEqual(r, {"ready": True, "reasons": []})

    def test_not_ready_reasons(self):
        r = self.s2d_view(nodes=(0, 2, 0), vdisk=(1, ["Degraded"]), jobs=["Volume1-Repair"], maintenance=1, not_healthy=2)["readiness"]
        self.assertFalse(r["ready"])
        self.assertEqual([x["code"] for x in r["reasons"]],
                         ["nodeNotUp", "virtualDiskNotHealthy", "storageJob", "disksInMaintenance", "disksNotHealthy"])
        self.assertEqual(r["reasons"][0], {"code": "nodeNotUp", "name": "node-b", "state": "Paused"})
        self.assertEqual(r["reasons"][1]["state"], "Warning, Degraded")
        self.assertEqual(r["reasons"][3]["count"], 1)

    def test_not_read_is_never_ready(self):
        r = self.s2d_view(skip=("jobs",))["readiness"]
        self.assertEqual(r, {"ready": False, "reasons": [{"code": "notRead", "part": "jobs"}]})

    def test_q1_health_faults(self):
        """Q1: the Health Service's faults as a part; the backend decides `blocks` by PerceivedSeverity, not the agent's flag"""
        def f(sev, blocks):
            return {"name": f"Fault{sev}", "faultId": "{x}", "severity": sev, "severityName": str(sev), "blocks": blocks,
                    "reason": "r", "description": "LabVol1", "location": None, "recommendedActions": ["Expand the volume.", 3]}
        d = self.s2d_view(faults=[f(5, True), f(6, False)])
        items = d["parts"]["faults"]["items"]
        # the blocking ones first
        self.assertEqual([(x["severity"], x["blocks"]) for x in items], [(6, True), (5, False)])
        self.assertEqual(items[1]["recommendedActions"], ["Expand the volume."])
        self.assertEqual(d["parts"]["faults"]["summary"], {"total": 2, "blocking": 1})
        self.assertEqual(d["readiness"]["reasons"], [{"code": "healthFault", "name": "Fault6", "state": "6", "description": "LabVol1"}])
        self.assertEqual(self.s2d_view(faults=[f(4, False)])["readiness"], {"ready": True, "reasons": []})
        self.assertEqual(self.s2d_view(faults=[], skip=("faults",))["readiness"]["reasons"], [{"code": "notRead", "part": "faults"}])

    def test_no_readiness_without_s2d(self):
        self.assertIsNone(ci.readiness({}, False))

    def test_guest_links(self):
        row = {"id": uuid.UUID(CID), "name": "cluster-2", "fqdn": None, "s2d": False, "id_source": "wmi", "reported_at": NOW,
               "first_seen": NOW, "parts": "{}", "members": "[]", "guest_clusters": "[]",
               "host_clusters": json.dumps([{"clusterId": CID2, "name": "cluster-1", "nodes": [
                   {"nodeId": NODE, "hostname": "vm-a", "host": "node-b", "hostNodeId": NODE2}]}])}
        d = ci.detail(row)
        self.assertEqual(d["hostClusters"], [{"clusterId": CID2, "name": "cluster-1", "nodes": [
            {"nodeId": NODE, "hostname": "vm-a", "host": "node-b", "hostNodeId": NODE2}]}])
        self.assertEqual(d["guestClusters"], [])
        self.assertEqual(ci.detail({**row, "host_clusters": None})["hostClusters"], [])


if __name__ == "__main__":
    unittest.main()


class OneQueryTests(unittest.TestCase):
    """The list is one query per page and the detail one query (10,000 nodes: no query per cluster or node)"""

    class Pool:
        def __init__(self, rows):
            self.rows, self.calls = rows, []

        async def fetch(self, sql, *args):
            self.calls.append(sql)
            return self.rows

        async def fetchrow(self, sql, *args):
            self.calls.append(sql)
            return self.rows[0] if self.rows else None

    def row(self):
        parts = ci.normalize(fs_inventory(), NODE, "FSN1", NOW)["parts"]
        return {"id": uuid.UUID(CID), "name": "FSCLU", "fqdn": None, "s2d": False, "id_source": "wmi", "reported_at": NOW,
                "first_seen": NOW, "parts": json.dumps(parts), "members": 2, "total": 7,
                "run_id": None, "global_kill": None, "cluster_kill": None}

    def test_list_and_detail(self):
        import asyncio

        from routers import clusters
        pool = self.Pool([self.row()] * 3)
        body = asyncio.run(clusters.list_clusters(limit=3, offset=0, search=None, db=pool))
        self.assertEqual(len(pool.calls), 1)
        self.assertEqual(body["total"], 7)
        self.assertEqual(len(body["clusters"]), 3)
        pool = self.Pool([{**self.row(), "members": json.dumps([])}])
        asyncio.run(clusters.get_cluster(CID, db=pool))
        self.assertEqual(len(pool.calls), 1)


class CodesAndLocalTests(unittest.TestCase):
    def test_disk_ok_by_codes_not_names(self):
        self.assertTrue(ci.disk_ok({"health": 0, "operationalStatus": ["OK"], "statusCodes": [2]}))
        # a German name with code 2: OK; the English name with another code: not
        self.assertTrue(ci.disk_ok({"health": 0, "operationalStatus": ["In Ordnung"], "statusCodes": [2]}))
        self.assertFalse(ci.disk_ok({"health": 0, "operationalStatus": ["OK"], "statusCodes": [2, 0xD016]}))
        self.assertFalse(ci.disk_ok({"health": 0, "operationalStatus": ["OK"], "statusCodes": [13]}))
        # C9-4: never by the name - without codes not OK (unknown is never healthy)
        self.assertFalse(ci.disk_ok({"health": 0, "operationalStatus": ["OK"]}))

    def test_c9_4_maintenance_by_the_codes_also_from_a_round_8_agent(self):
        # the 09:49 lab state as a round 8 agent sent it: [53270] with maintenance false and a count of 0
        group = {"name": "S2N2", "total": 4, "healthy": 0, "warning": 4, "unhealthy": 0, "unknownHealth": 0, "maintenance": 0,
                 "inMaintenanceCount": 0, "disks": [{"name": "Msft Virtual Disk", "health": 1, "statusCodes": [53270],
                                                     "operationalStatus": ["In Maintenance Mode"], "maintenance": False,
                                                     "inMaintenance": False} for _ in range(4)]}
        inv = {"id": CID, "readAt": "2026-12-20T08:53:15Z", "s2d": True, "parts": {"disks": {"ok": True, "items": [group]}}}
        part = ci.normalize(inv, NODE, "S2N3", NOW)["parts"]["disks"]
        g = part["items"][0]
        self.assertEqual((g["maintenance"], g["inMaintenanceCount"], part["summary"]["maintenance"]), (4, 4, 4))
        self.assertTrue(all(d["maintenance"] and d["inMaintenance"] for d in g["disks"]))
        # Starting (0xD01C) and Stopping (0xD01D) Maintenance Mode count as maintenance, not as fully in it; round 8's
        # 0xD011..0xD013 (MSFT_Disk's Not Ready, No Media, Offline) are no physical disk maintenance codes
        for d, code in zip(group["disks"], (0xD01C, 0xD01D, 0xD012, 0xD011)):
            d["statusCodes"] = [code]
        g = ci.normalize(inv, NODE, "S2N3", NOW)["parts"]["disks"]["items"][0]
        self.assertEqual((g["maintenance"], g["inMaintenanceCount"]), (2, 0))

    def test_local_values_are_cleaned(self):
        value = ci.local_values({"readAt": "2026-12-17T09:00:00Z", "totalMb": 1024, "freeMb": "x", "extra": 1,
                                 "vms": [{"name": "VM1", "neededMb": 2048, "running": True, "evil": "x"}] * 3,
                                 "policy": {"locked": False, "reason": "full language mode"}})
        self.assertEqual(value["freeMb"], None)
        self.assertNotIn("extra", value)
        self.assertEqual(len(value["vms"]), 3)
        self.assertNotIn("evil", value["vms"][0])
        self.assertIs(value["policy"]["locked"], False)
        self.assertIsNone(ci.local_values(None))
        self.assertEqual(len(ci.local_values({"vms": [{"name": "v"}] * 5000})["vms"]), ci.MAX_VMS)

    def test_local_values_of_round_three(self):
        value = ci.local_values({"hyperV": True, "build": "20348.2849", "buildNumber": 20348, "ubr": 2849, "restartPending": False,
                                 "restartReasons": ["x"], "updateSource": "WSUS https://wsus.example.test:8531", "autoInstall": False,
                                 "autoUpdate": "AUOptions 3", "exchange": False, "accessPoint": 1,
                                 "vms": [{"name": "VM1", "stopAction": 3, "stopActionName": "save"}]})
        self.assertEqual((value["hyperV"], value["build"], value["ubr"], value["restartPending"], value["exchange"], value["accessPoint"],
                          value["updateSource"], value["vms"][0]["stopActionName"]),
                         (True, "20348.2849", 2849, False, False, 1, "WSUS https://wsus.example.test:8531", "save"))
        self.assertIsNone(ci.local_values({"exchange": "yes"})["exchange"])  # never a text for a yes/no

    def test_q4_windows_updates_own_setting_is_kept_as_information(self):
        value = ci.local_values({"autoInstall": None, "autoUpdate": "no AUOptions policy", "wuaNotificationLevel": 1,
                                 "wuaSetting": "Windows Update's own setting (NotificationLevel): 1 disabled - information only"})
        self.assertEqual((value["wuaNotificationLevel"], value["autoInstall"]), (1, None))  # kept; it never sets autoInstall
        self.assertIn("information only", value["wuaSetting"])
        self.assertIsNone(ci.local_values({"wuaNotificationLevel": "3"})["wuaNotificationLevel"])


class PoolDisksTests(unittest.TestCase):
    """The node page's pool disks (Hardware -> Disks): the node's storage node group of the stored inventory"""

    GROUP = {"name": "SRV-01", "total": 2, "healthy": 1, "warning": 1, "unhealthy": 0, "unknownHealth": 0,
             "maintenance": 1, "disks": [
                 {"name": "Disk 2", "serial": "SER-2", "health": 1, "healthName": "Warning",
                  "operationalStatus": ["In Maintenance Mode"], "maintenance": True, "usage": "Auto-Select",
                  "mediaType": "SSD", "bus": "NVMe", "size": 3_840_000_000_000, "enclosure": None, "slot": None,
                  "extra": "not sent"},
                 {"name": "Disk 1", "serial": "SER-1", "health": 0, "healthName": "Healthy", "operationalStatus": ["OK"],
                  "maintenance": False, "usage": "Auto-Select", "mediaType": "HDD", "bus": "SAS",
                  "size": 4_000_000_000_000, "enclosure": 1, "slot": 3}]}

    def test_the_nodes_group_with_the_cluster_by_uuid(self):
        found = {"clusterId": CID, "cluster": "S2DCLU", "at": "2026-12-12T09:30:00Z", "group": self.GROUP}
        view = ci.pool_disks(json.dumps(found))  # asyncpg hands jsonb over as text without a codec
        self.assertEqual(view["clusterId"], CID)
        self.assertEqual(view["cluster"], "S2DCLU")
        self.assertEqual(view["readAt"], "2026-12-12T09:30:00Z")
        self.assertEqual(view["total"], 2)
        self.assertEqual([d["name"] for d in view["disks"]], ["Disk 2", "Disk 1"], "the agent's order: problems first")
        self.assertEqual(set(view["disks"][0]), set(ci.POOL_DISK_FIELDS))
        self.assertEqual((view["disks"][1]["mediaType"], view["disks"][1]["size"], view["disks"][1]["healthName"]),
                         ("HDD", 4_000_000_000_000, "Healthy"))

    def test_nothing_without_a_group(self):
        for value in (None, "null", {}, {"clusterId": CID, "group": None}, {"group": self.GROUP},
                      {"clusterId": CID, "group": "x"}):
            self.assertIsNone(ci.pool_disks(value), value)

    def test_one_correlated_subquery_matching_the_short_name(self):
        sql = ci.POOL_DISKS_SQL.format(node="h.node_id")
        self.assertTrue(sql.startswith("(SELECT ") and sql.endswith(")"))
        self.assertIn("m.node_id = h.node_id", sql)
        self.assertIn("LOWER(SPLIT_PART(g->>'name', '.', 1)) = m.host", sql)
        self.assertIn("LIMIT 1", sql)
