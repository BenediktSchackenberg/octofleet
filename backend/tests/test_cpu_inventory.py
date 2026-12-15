"""The processor block: a list of processors (a multi-socket Windows machine) is stored and served as one object."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from auth import CurrentUser, get_current_user
from cpu_inventory import normalize_cpu, normalize_stored
from dependencies import get_db
from main import app


def socket(designation, **extra):
    return {"name": "Example Xeon 6000 @ 2.10GHz", "manufacturer": "GenuineIntel", "cores": 16, "logicalProcessors": 32,
            "maxClockSpeedMHz": 2100, "architecture": "x64", "socketDesignation": designation, "l2CacheKB": 32768,
            "l3CacheKB": 38400, "processorId": "BFEBFBFF000806F8", **extra}


class NormalizeCpuTests(unittest.TestCase):
    def test_two_sockets_are_one_object_with_totals(self):
        cpu = normalize_cpu([socket("P0"), socket("P1")])
        self.assertEqual(cpu["name"], "Example Xeon 6000 @ 2.10GHz")
        self.assertEqual(cpu["sockets"], 2)
        self.assertEqual((cpu["cores"], cpu["logicalProcessors"]), (32, 64))
        self.assertEqual((cpu["l2CacheKB"], cpu["l3CacheKB"]), (65536, 76800))
        self.assertEqual(cpu["maxClockSpeedMHz"], 2100)
        self.assertEqual(cpu["socketDesignation"], "P0, P1")
        self.assertEqual(cpu["architecture"], "x64")
        self.assertEqual([p["socketDesignation"] for p in cpu["processors"]], ["P0", "P1"])

    def test_different_models_are_both_named(self):
        cpu = normalize_cpu([socket("CPU1"), socket("CPU2", name="Example Xeon 7000", maxClockSpeedMHz=2400)])
        self.assertEqual(cpu["name"], "Example Xeon 6000 @ 2.10GHz / Example Xeon 7000")
        self.assertEqual(cpu["maxClockSpeedMHz"], 2400)

    def test_missing_and_odd_values(self):
        cpu = normalize_cpu([socket("P0", cores=None, socketDesignation=""), socket("", cores="8"), "junk"])
        self.assertEqual(cpu["cores"], 8)
        self.assertEqual(cpu["socketDesignation"], "")  # none reported: the first one's (empty)
        self.assertEqual(cpu["sockets"], 2)

    def test_one_processor_and_other_values_stay(self):
        one = socket("U3E1")
        self.assertEqual(normalize_cpu([one]), one)
        self.assertEqual(normalize_cpu([]), {})
        for value in (one, {}, None, "not json", {"error": "Access denied"}):
            self.assertEqual(normalize_cpu(value), value)

    def test_a_stored_json_string_is_decoded(self):
        self.assertEqual(normalize_cpu(json.dumps([socket("P0"), socket("P1")]))["sockets"], 2)
        self.assertEqual(normalize_cpu(json.dumps(socket("P0"))), socket("P0"))


class NormalizeStoredTests(unittest.TestCase):
    def _pool(self, conn):
        pool = MagicMock()
        pool.acquire.return_value.__aenter__.return_value = conn
        return pool

    def test_stored_lists_become_objects(self):
        node = uuid4()
        stored = json.dumps([socket("P0"), socket("P1")])
        conn = AsyncMock()
        conn.fetch.return_value = [{"node_id": node, "cpu": stored}]
        self.assertEqual(asyncio.run(normalize_stored(self._pool(conn))), 1)
        self.assertIn("jsonb_typeof(cpu) = 'array'", conn.fetch.call_args.args[0])
        node_id, new, old = conn.execute.call_args.args[1:]
        self.assertEqual((node_id, old), (node, stored))
        self.assertEqual(json.loads(new)["sockets"], 2)

    def test_none_stored_and_a_failing_database(self):
        conn = AsyncMock()
        conn.fetch.return_value = []
        self.assertEqual(asyncio.run(normalize_stored(self._pool(conn))), 0)
        conn.execute.assert_not_called()
        conn.fetch.side_effect = RuntimeError("down")
        with self.assertLogs("cpu_inventory", level="ERROR"):
            self.assertEqual(asyncio.run(normalize_stored(self._pool(conn))), 0)


class HardwareRoutesTests(unittest.TestCase):
    def tearDown(self):
        app.dependency_overrides.clear()

    def _client(self, conn, permissions):
        pool = MagicMock()
        pool.acquire.return_value.__aenter__.return_value = conn
        app.dependency_overrides[get_db] = lambda: pool
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(str(uuid4()), "admin", permissions)
        return TestClient(app, raise_server_exceptions=False)  # no "with": startup would connect to the database

    def test_submitted_processor_list_is_stored_as_one_object(self):
        conn = AsyncMock()
        client = self._client(conn, ["inventory:write"])
        try:
            with patch("routers.inventory.upsert_node", AsyncMock(return_value=uuid4())):
                response = client.post("/api/v1/inventory/hardware", json={
                    "hostname": "host-a", "cpu": [socket("P0"), socket("P1")], "ram": {"totalGB": 512}})
        finally:
            client.close()
        self.assertEqual(response.status_code, 200, response.text)
        stored = json.loads(conn.execute.call_args.args[2])
        self.assertEqual((stored["sockets"], stored["cores"], stored["name"]), (2, 32, "Example Xeon 6000 @ 2.10GHz"))

    def test_stored_processor_list_is_served_as_one_object(self):
        conn = AsyncMock()
        conn.fetchrow.side_effect = [
            {"id": uuid4()},
            {"cpu": json.dumps([socket("P0"), socket("P1")]), "ram": "{}", "disks": "{}", "mainboard": "{}", "bios": "{}",
             "gpu": "[]", "nics": "[]", "virtualization": None, "updated_at": None},
        ]
        client = self._client(conn, ["inventory:read", "hardware:read"])
        try:
            response = client.get("/api/v1/inventory/hardware/host-a")
        finally:
            client.close()
        self.assertEqual(response.status_code, 200, response.text)
        cpu = response.json()["data"]["cpu"]
        self.assertEqual((cpu["sockets"], cpu["logicalProcessors"], cpu["socketDesignation"]), (2, 64, "P0, P1"))
