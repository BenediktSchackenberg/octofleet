"""The virtualization block: the "none none" hypervisor of older Linux agents is a physical machine."""
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from auth import CurrentUser, get_current_user
from dependencies import get_db
from main import app
from virtualization import normalize_virtualization


class NormalizeVirtualizationTests(unittest.TestCase):
    def test_none_once_or_more_is_a_physical_machine(self):
        for hypervisor in ("none", "none\nnone", "none none", " None\n"):
            self.assertEqual(normalize_virtualization({"isVirtual": True, "hypervisor": hypervisor, "manufacturer": "LENOVO"}),
                             {"isVirtual": False, "hypervisor": "", "manufacturer": "LENOVO"}, hypervisor)

    def test_real_values_stay(self):
        for virt in ({"isVirtual": True, "hypervisor": "KVM"}, {"isVirtual": False, "hypervisor": ""},
                     {"isVirtual": True, "hypervisor": "Hyper-V", "manufacturer": "Microsoft Corporation"},
                     {"isVirtual": True}, None, [], "not json"):
            self.assertEqual(normalize_virtualization(virt), virt)

    def test_a_stored_json_string_is_decoded(self):
        self.assertEqual(normalize_virtualization('{"isVirtual": true, "hypervisor": "none\\nnone"}'),
                         {"isVirtual": False, "hypervisor": ""})
        self.assertEqual(normalize_virtualization('{"isVirtual": true, "hypervisor": "KVM"}'),
                         {"isVirtual": True, "hypervisor": "KVM"})


class HardwareRoutesTests(unittest.TestCase):
    def tearDown(self):
        app.dependency_overrides.clear()

    def _client(self, conn, permissions):
        pool = MagicMock()
        pool.acquire.return_value.__aenter__.return_value = conn
        app.dependency_overrides[get_db] = lambda: pool
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(str(uuid4()), "admin", permissions)
        return TestClient(app, raise_server_exceptions=False)  # no "with": startup would connect to the database

    def test_node_hardware_of_a_stored_none_none_report_is_physical(self):
        conn = AsyncMock()
        conn.fetchrow.side_effect = [
            {"id": uuid4()},
            {"cpu": "{}", "ram": json.dumps({"totalGB": 16}), "disks": "{}", "mainboard": "{}", "bios": "{}",
             "gpu": "[]", "nics": "[]", "virtualization": json.dumps({"isVirtual": True, "hypervisor": "none\nnone"}),
             "updated_at": None},
        ]
        client = self._client(conn, ["inventory:read", "hardware:read"])
        try:
            response = client.get("/api/v1/inventory/hardware/laptop-1")
        finally:
            client.close()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["virtualization"], {"isVirtual": False, "hypervisor": ""})

    def test_submitted_none_none_report_is_stored_as_physical(self):
        conn = AsyncMock()
        client = self._client(conn, ["inventory:write"])
        try:
            with patch("routers.inventory.upsert_node", AsyncMock(return_value=uuid4())):
                response = client.post("/api/v1/inventory/hardware", json={
                    "hostname": "laptop-1", "cpu": {"name": "CPU"}, "ram": {"totalGB": 16},
                    "virtualization": {"isVirtual": True, "hypervisor": "none\nnone", "manufacturer": "LENOVO"}})
        finally:
            client.close()
        self.assertEqual(response.status_code, 200, response.text)
        stored = json.loads(conn.execute.call_args.args[-1])
        self.assertEqual(stored, {"isVirtual": False, "hypervisor": "", "manufacturer": "LENOVO"})
