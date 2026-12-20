"""Who may call the agent-mode AD discovery routes (ad_agent_discovery.py): creating or editing an agent source and
searching discovery nodes need a user with settings:write (the discovery manage permission, as for LDAPS sources);
the shared agent key never; a preview, its result and the delete impact the same; the agent routes (policy, batches,
failure, preview result) need inventory:write, which the agent key
has and a viewer has not."""
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient

from auth import ROLE_PERMISSIONS, CurrentUser, get_current_user
from dependencies import _permissions_for_scopes, get_db, verify_api_key
from main import app

ID = "00000000-0000-0000-0000-000000000000"
ADMIN_ROUTES = (
    ("POST", "/api/v1/discovery/agent-sources", "settings:write"),
    ("PATCH", f"/api/v1/discovery/agent-sources/{ID}", "settings:write"),
    ("GET", "/api/v1/discovery/agent-nodes?q=ws", "settings:write"),
    ("GET", "/api/v1/discovery/agent-sources", "nodes:read"),
    ("POST", "/api/v1/discovery/agent-sources/preview", "settings:write"),
    ("GET", f"/api/v1/discovery/agent-sources/preview/{ID}", "settings:write"),
    ("GET", f"/api/v1/discovery/sources/{ID}/delete-impact", "settings:write"),
    ("DELETE", f"/api/v1/discovery/sources/{ID}", "settings:write"),
)
AGENT_ROUTES = (
    ("GET", "/api/v1/agent/ad-discovery/policy/WS-A"),
    ("POST", "/api/v1/agent/ad-discovery/batches"),
    ("POST", "/api/v1/agent/ad-discovery/failure"),
    ("POST", "/api/v1/agent/ad-discovery/preview-result"),
)


def agent_key():
    return CurrentUser("system", "system", _permissions_for_scopes(["agent"]))


class AgentDiscoveryRoutes(unittest.TestCase):
    def setUp(self):
        app.dependency_overrides[verify_api_key] = lambda: {"sub": "user"}
        app.dependency_overrides[get_db] = lambda: None  # a route that passes the check fails later (500), never 403

    def tearDown(self):
        app.dependency_overrides.clear()

    def status(self, method, path):
        client = TestClient(app, raise_server_exceptions=False)  # no "with": startup would connect to the database
        return client.request(method, path, json={}).status_code

    def test_admin_routes_need_a_user_with_the_permission(self):
        for method, path, permission in ADMIN_ROUTES:
            app.dependency_overrides[get_current_user] = lambda p=permission: CurrentUser(str(uuid4()), "u", [p])
            self.assertNotIn(self.status(method, path), (401, 403), (method, path))
            others = [p for p in ROLE_PERMISSIONS["operator"] if p != permission]
            app.dependency_overrides[get_current_user] = lambda o=others: CurrentUser(str(uuid4()), "u", o)
            self.assertEqual(self.status(method, path), 403, (method, path))
            app.dependency_overrides[get_current_user] = agent_key
            self.assertEqual(self.status(method, path), 403, ("agent key", method, path))

    def test_agent_routes_take_the_agent_key_not_a_viewer(self):
        for method, path in AGENT_ROUTES:
            app.dependency_overrides[get_current_user] = agent_key
            self.assertNotIn(self.status(method, path), (401, 403), (method, path))
            app.dependency_overrides[get_current_user] = \
                lambda: CurrentUser(str(uuid4()), "viewer", ROLE_PERMISSIONS["viewer"])
            self.assertEqual(self.status(method, path), 403, (method, path))
