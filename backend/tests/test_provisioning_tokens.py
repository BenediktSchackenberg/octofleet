"""Provisioning callbacks and Ubuntu seeds must be bound to one active task."""

import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import main as backend_main
from auth import CurrentUser, get_current_user
from logging_config import safe_path
from main import app
from main import get_db as main_get_db
from provisioning_config import ProvisioningConfig
from provisioning_tokens import token_for_task
from routers import provisioning
from routers.provisioning_domain import generate_autounattend

TASK_ID = "7d5102f4-4d18-4f4b-9bbf-84ec637b53e4"
MAC = "00-11-22-33-44-55"


class FakeDB:
    def __init__(self):
        self.task = {
            "id": TASK_ID, "mac_address": "00:11:22:33:44:55", "hostname": "test-ubuntu",
            "status": "pending", "os_type": "linux", "os_version": "24.04",
            "wim_path": "/images/test.wim", "wim_index": 1,
            "ipxe_template": "#!ipxe\nset token ${PROVISIONING_TOKEN}",
        }
        self.writes = []

    async def fetchrow(self, query, *args):
        if "provisioning_task_events" in query:
            return {"id": "event-id", "task_id": TASK_ID, "event": "booted",
                    "message": None, "progress": 5, "created_at": datetime.now(timezone.utc)}
        return self.task

    async def execute(self, query, *args):
        self.writes.append((query, args))
        return "UPDATE 1"


class ProvisioningTokenTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        app.dependency_overrides[provisioning.get_db] = lambda: self.db
        app.dependency_overrides[main_get_db] = lambda: self.db
        self.client = TestClient(app, raise_server_exceptions=False)
        self.config = ProvisioningConfig(
            pxe_server_url="https://pxe.example.test", nfs_server="nfs.example.test",
            nfs_export_path="/exports/ubuntu-{version}",
        )
        self.config_patch = patch.object(provisioning, "load_config", AsyncMock(return_value=self.config))
        self.config_patch.start()

    def tearDown(self):
        self.client.close()
        self.config_patch.stop()
        app.dependency_overrides.clear()

    def test_missing_and_wrong_tokens_cannot_change_tasks(self):
        requests = [
            ("post", f"/api/v1/provisioning/tasks/{MAC}/status", {"status": "completed"}),
            ("post", "/api/v1/pxe/callback", {"mac": MAC, "step": "completed"}),
            ("post", f"/api/v1/provisioning/tasks/{TASK_ID}/events", {"event": "done"}),
        ]
        for method, url, body in requests:
            self.assertEqual(self.client.request(method, url, json=body).status_code, 401, url)
            self.assertEqual(self.client.request(
                method, url, json=body, headers={"X-Provisioning-Token": "wrong"}
            ).status_code, 403, url)
        self.assertEqual(self.db.writes, [])

    def test_seed_and_boot_require_correct_task_token(self):
        token = token_for_task(TASK_ID)
        seed = f"/api/v1/pxe/autoinstall/{MAC}"
        self.assertEqual(self.client.get(f"{seed}/user-data").status_code, 404)
        self.assertEqual(self.client.get(f"{seed}/wrong/user-data").status_code, 403)
        self.assertEqual(self.client.get(f"/api/v1/pxe/{MAC}").status_code, 401)
        self.assertEqual(self.client.get(f"/api/v1/pxe/{MAC}?token=wrong").status_code, 403)
        self.assertEqual(self.db.writes, [])

        boot = self.client.get(f"/api/v1/pxe/{MAC}?token={token}")
        self.assertEqual(boot.status_code, 200)
        self.assertIn(f"/autoinstall/{MAC}/{token}/", boot.text)
        user_data = self.client.get(f"{seed}/{token}/user-data")
        self.assertEqual(user_data.status_code, 200)
        self.assertIn('password: "!"', user_data.text)
        self.assertIn("install-server: false", user_data.text)
        self.assertIn("allow-pw: false", user_data.text)
        self.assertNotIn("$6$", user_data.text)
        self.assertEqual(self.client.get(f"{seed}/{token}/meta-data").status_code, 200)

    def test_token_is_task_specific_and_expires_when_task_closes(self):
        other = token_for_task("d0a27cbf-fcbc-427a-a5b1-8296c88485f2")
        path = f"/api/v1/pxe/autoinstall/{MAC}/{other}/user-data"
        self.assertEqual(self.client.get(path).status_code, 403)
        self.db.task["status"] = "completed"
        own = token_for_task(TASK_ID)
        self.assertEqual(self.client.get(f"/api/v1/pxe/autoinstall/{MAC}/{own}/user-data").status_code, 403)

    def test_authorized_operator_can_get_boot_url_and_callback(self):
        app.dependency_overrides[get_current_user] = lambda: CurrentUser("admin", "admin", ["nodes:write"])
        bootstrap = self.client.get(f"/api/v1/provisioning/tasks/{TASK_ID}/bootstrap")
        self.assertEqual(bootstrap.status_code, 200)
        self.assertEqual(bootstrap.headers["Cache-Control"], "no-store")
        token = bootstrap.json()["token"]
        self.assertIn(f"?token={token}", bootstrap.json()["boot_url"])
        status = self.client.post(f"/api/v1/provisioning/tasks/{MAC}/status",
                                  json={"status": "booting"}, headers={"X-Provisioning-Token": token})
        self.assertEqual(status.status_code, 200)
        callback = self.client.post("/api/v1/pxe/callback", json={"mac": MAC, "step": "image_applying"},
                                    headers={"X-Provisioning-Token": token})
        self.assertEqual(callback.status_code, 200)
        event = self.client.post(f"/api/v1/provisioning/tasks/{TASK_ID}/events", json={"event": "booted"},
                                 headers={"X-Provisioning-Token": token})
        self.assertEqual(event.status_code, 200)
        self.assertTrue(self.db.writes)

    def test_seed_token_is_redacted_from_backend_logs(self):
        token = token_for_task(TASK_ID)
        path = f"/api/v1/pxe/autoinstall/{MAC}/{token}/user-data"
        self.assertEqual(safe_path(path), f"/api/v1/pxe/autoinstall/{MAC}/[redacted]/user-data")

    def test_ubuntu_ssh_keys_are_opt_in_and_passwords_stay_locked(self):
        key = "ssh-ed25519 QUJDRA== operator@example.test"
        self.config.ubuntu_ssh_authorized_keys = [key]
        token = token_for_task(TASK_ID)
        response = self.client.get(f"/api/v1/pxe/autoinstall/{MAC}/{token}/user-data")
        self.assertEqual(response.status_code, 200)
        self.assertIn("install-server: true", response.text)
        self.assertIn(key, response.text)
        self.assertIn("allow-pw: false", response.text)

        self.assertEqual(self.client.get("/api/v1/provisioning/autoinstall/test-ubuntu").status_code, 401)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser("admin", "admin", ["nodes:write"])
        with patch.object(backend_main, "load_config", AsyncMock(return_value=self.config)):
            old_route = self.client.get("/api/v1/provisioning/autoinstall/test-ubuntu?api_url=https://api.example.test")
        self.assertEqual(old_route.status_code, 200)
        self.assertIn(key, old_route.text)
        self.assertIn('password: "!"', old_route.text)
        self.assertNotIn("$6$", old_route.text)

    def test_windows_answer_callback_carries_task_token(self):
        token = token_for_task(TASK_ID)
        xml = generate_autounattend("windows-test", "operator-password", agent_api_url="https://api.example.test",
                                   install_agent=False, provisioning_token=token)
        self.assertIn(f"'X-Provisioning-Token'='{token}'", xml)
        without_token = generate_autounattend("windows-test", "operator-password",
                                               agent_api_url="https://api.example.test", install_agent=False)
        self.assertNotIn("/api/v1/pxe/callback", without_token)


if __name__ == "__main__":
    unittest.main()
