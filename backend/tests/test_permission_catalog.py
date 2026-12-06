"""The role editor's permission list (GET /api/v1/permissions/all) is exactly the set of permissions the
user routes check. Before, it offered permissions no route checks (terminal:access, security:*,
roles:read, nodes:assign) and lacked ones that routes do check (terminal:write for the remote shell
and screen, nodes:reboot, api-keys:*, inventory:read, ...), so a custom role could not be given them."""
import unittest

from route_table import api_routes

from dependencies import _permissions_for_scopes
from main import app
from routers.rbac import ALL_PERMISSIONS

# The agent's own permissions: checked on the routes the agents call, never for a role.
AGENT_ONLY = {"inventory:write", "jobs:poll", "terminal:pending", "nodes:heartbeat"}
CHECKERS = ("require_permission", "require_user_permission", "require_any_permission", "require_permission_or_query")


def _checked_permissions(dependant, found):
    for dep in dependant.dependencies:
        call = dep.call
        if getattr(call, "__qualname__", "").split(".")[0] in CHECKERS and call.__closure__:
            for name, cell in zip(call.__code__.co_freevars, call.__closure__):
                if name in ("permission", "permissions"):
                    value = cell.cell_contents
                    found.update(value if isinstance(value, (list, tuple)) else [value])
        _checked_permissions(dep, found)
    return found


class PermissionCatalogTests(unittest.TestCase):
    def test_the_catalog_is_what_the_routes_check(self):
        checked = set()
        for route in api_routes(app):
            _checked_permissions(route.dependant, checked)
        self.assertTrue(checked, "no permission checks found - did the checkers move?")
        self.assertEqual(set(ALL_PERMISSIONS) - checked, set(), "offered but checked by no route")
        self.assertEqual(checked - AGENT_ONLY - set(ALL_PERMISSIONS), set(), "checked but not offered")

    def test_agent_permissions_are_not_offered(self):
        self.assertFalse((set(_permissions_for_scopes(["agent"])) - {"jobs:read"}) & set(ALL_PERMISSIONS))

    def test_the_built_in_roles_use_catalog_permissions_only(self):
        from auth import ROLE_PERMISSIONS
        for role, permissions in ROLE_PERMISSIONS.items():
            unknown = set(permissions) - set(ALL_PERMISSIONS) - {"*", "nodes:assign"}
            self.assertEqual(unknown, set(), role)


if __name__ == "__main__":
    unittest.main()
