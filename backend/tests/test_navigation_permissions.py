"""A link in the menu leads to a page the user can read.

frontend/src/lib/navigation.ts lists every page with the permissions that show its link. They must be the permissions of
the API routes the page cannot do without (PAGE_ROUTES), so that a changed route or a new page fails here and not for a
user who gets an empty page or misses a link.
"""
import re
import unittest
from pathlib import Path

from route_table import api_routes

from auth import ROLE_PERMISSIONS, CurrentUser
from main import app

NAVIGATION = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "navigation.ts"

PAGE_ROUTES = {
    "/nodes": ["/nodes"],
    "/groups": ["/groups"],
    "/hardware": ["/hardware/fleet"],
    "/clusters": ["/clusters"],
    "/discovered": ["/discovered"],
    "/packages": ["/packages"],
    "/repo": ["/repo/files"],
    "/deployments": ["/deployments"],
    "/deployments/mssql": ["/mssql/assignments"],
    "/jobs": ["/jobs"],
    "/software-compare": ["/software/compare"],
    "/metering": ["/metering/dashboard"],
    "/security": ["/security/dashboard"],
    "/security/activity": ["/security/activity/users"],
    "/security/findings": ["/findings"],
    "/events": ["/events"],
    "/security/events": ["/events"],
    "/security/profiles": ["/monitoring/profiles"],
    "/security/rules": ["/security/rules"],
    "/security/detection-rules": ["/security/rules"],
    "/security/policies": ["/security/policies"],
    "/security/posture": ["/posture/snapshots/{node_id}", "/nodes/pick"],
    "/security/audit-log": ["/audit/ui-events"],
    "/security/evidence": ["/evidence/exports"],
    "/vulnerabilities": ["/vulnerabilities/by-node"],
    "/vulnerabilities/review": ["/vulnerabilities/review"],
    "/remediation": ["/remediation/jobs", "/remediation/packages", "/remediation/rules"],
    "/compliance": ["/baselines"],
    "/compliance/drift": ["/baselines/drift"],
    "/compliance/baselines/new": ["/baselines"],
    "/baselines/templates": ["/baselines/templates"],
    "/patches": ["/patches/catalog"],
    "/patches/catalog": ["/patches/catalog/{patch_id}"],
    "/patches/deployments/new": ["/patches/catalog"],
    "/patches/updates": ["/patches/fleet"],
    "/patches/linux-rules": ["/patches/linux-rules"],
    "/patches/explorer": ["/patches/explorer/by-update"],
    "/performance": ["/metrics/fleet"],
    "/reports": ["/reports/catalog"],
    "/reports/backup-ampel": ["/mssql/backup-ampel"],
    "/query": ["/query/dashboards"],
    "/provisioning": ["/provisioning/tasks", "/provisioning/images"],
    "/provisioning/admin": ["/provisioning/config"],
    "/content": ["/content/dashboard"],
    "/sql": ["/mssql/configs"],
    "/services": ["/services"],
    "/admin/agents": ["/admin/agent-activity"],
    "/api-keys": ["/api-keys"],
    "/users": ["/users", "/roles"],
    "/alerts": ["/alert-rules", "/alert-channels"],
    "/audit": ["/audit"],
    "/settings/enrollment": ["/enrollment-tokens"],
    "/settings/security": ["/security/password-policy"],
    "/settings/failover-clusters": ["/settings/failover-clusters"],
    "/settings/maintenance-windows": ["/maintenance-windows"],
    "/settings/windows-update": ["/patches/au-options"],
    "/settings/provisioning": ["/provisioning/config"],
    "/settings/mitigations": ["/vulnerabilities/mitigations"],
    "/settings/vulnerability-mappings": ["/vulnerabilities/checks"],
    "/settings/device-notifications": ["/settings/device-notifications"],
    "/settings/logging": ["/settings/logging"],
    "/settings/retention": ["/retention"],
    "/settings/discovery": ["/discovery/sources"],
    "/settings/discovery/rules": ["/discovery/rules"],
    "/settings/discovery/ignore": ["/discovery/ignore-rules"],
    "/settings/discovery/eol": ["/discovery/eol-overrides"],
    "/settings/discovery/ad": ["/discovery/sources"],
    "/settings/discovery/neighbors": ["/discovery/neighbor-settings"],
    "/settings/discovery/probe": ["/discovery/probes"],
    "/settings/discovery/push": ["/client-push/settings"],
    "/settings/discovery/host-keys": ["/client-push/host-keys"],
    "/settings/discovery/reference": ["/discovery/data-sources"],
}
# Dashboard, Tasks and Notifications show each part to those who may read it; Settings shows when one of its pages does
WITHOUT_PERMISSION = {"/", "/tasks", "/settings", "/login", "/change-password", "/notifications"}


def navigation_pages():
    pages = {}
    for line in NAVIGATION.read_text(encoding="utf-8").splitlines():
        path = re.match(r'\s*\{ path: "([^"]+)"', line)
        if path:
            permissions = re.search(r"permission: \[([^\]]*)\]", line)
            pages[path[1]] = set(re.findall(r'"([^"]+)"', permissions[1])) if permissions else set()
    return pages


def permissions_of(dependant):
    """The permissions a route checks: the strings its require_permission(...) closures hold."""
    found = set()
    call = dependant.call
    if getattr(call, "__name__", "") == "permission_checker":
        for cell in call.__closure__ or ():
            value = cell.cell_contents
            found |= {value} if isinstance(value, str) else {v for v in value if isinstance(v, str)} if isinstance(value, (tuple, list)) else set()
    for dependency in dependant.dependencies:
        found |= permissions_of(dependency)
    return found


class NavigationPermissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages = navigation_pages()
        cls.routes = {route.path: permissions_of(route.dependant) for route in api_routes(app) if "GET" in route.methods}

    def test_every_page_is_listed_here(self):
        self.assertEqual(set(self.pages), set(PAGE_ROUTES) | WITHOUT_PERMISSION)
        self.assertEqual({path for path, needed in self.pages.items() if not needed}, WITHOUT_PERMISSION)

    def test_the_link_needs_what_the_page_reads(self):
        for path, routes in PAGE_ROUTES.items():
            with self.subTest(page=path):
                needed = set()
                for route in routes:
                    self.assertIn(f"/api/v1{route}", self.routes)
                    needed |= self.routes[f"/api/v1{route}"]
                self.assertEqual(self.pages[path], needed)

    def test_what_the_built_in_roles_see(self):
        def sees(role, path):
            user = CurrentUser("id", role, ROLE_PERMISSIONS[role])
            return all(user.has_permission(p) for p in self.pages[path])

        self.assertTrue(sees("auditor", "/audit"))
        self.assertFalse(sees("viewer", "/audit"))
        self.assertFalse(sees("operator", "/audit"))
        for path in ("/security", "/security/findings", "/events", "/vulnerabilities", "/compliance", "/security/policies"):
            self.assertTrue(sees("viewer", path), path)
        for path in ("/users", "/api-keys", "/settings/security", "/vulnerabilities/review", "/query"):
            self.assertFalse(sees("viewer", path), path)
