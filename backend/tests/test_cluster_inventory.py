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
                "total": 1}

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
                "first_seen": NOW, "parts": json.dumps(parts), "members": 2, "total": 7}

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
