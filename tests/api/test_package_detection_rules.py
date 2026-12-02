"""Detection rules: the package page's dialog posts to the route that exists, and the rule comes back.

The dialog posted to .../detection-rules (404) and closed as if it had worked. The route checks that the
version belongs to the package and answers bad input with 4xx (it inserted for any version, and a bad
type or ID was a 500).
"""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"


def _admin():
    return {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


def _package():
    r = requests.post(f"{API}/packages", headers=_admin(), timeout=10,
                      json={"name": f"rules-{uuid.uuid4().hex}", "displayName": "Detection rules test"})
    assert r.status_code == 200, r.text
    package_id = r.json()["id"]
    r = requests.post(f"{API}/packages/{package_id}/versions", headers=_admin(), timeout=10,
                      json={"version": "1.0", "filename": "setup.msi"})
    assert r.status_code == 200, r.text
    return package_id, r.json()["id"]


@pytest.fixture(scope="module")
def packages():
    first, second = _package(), _package()
    yield first, second
    for package_id, _ in (first, second):
        requests.delete(f"{API}/packages/{package_id}", headers=_admin(), timeout=10)


def test_round_trip(packages):
    (package_id, version_id), _ = packages
    rule = {"type": "msi", "config": {"productCode": "{11111111-2222-3333-4444-555555555555}"}}
    r = requests.post(f"{API}/packages/{package_id}/versions/{version_id}/rules", headers=_admin(), json=rule, timeout=10)
    assert r.status_code == 200, r.text
    rules = requests.get(f"{API}/packages/{package_id}/versions/{version_id}", headers=_admin(), timeout=10).json()["detectionRules"]
    assert [x["type"] for x in rules] == ["msi"]
    detect = requests.get(f"{API}/packages/{package_id}/versions/{version_id}/detect", headers=_admin(), timeout=10).json()
    assert detect["rules"][0]["config"]["productCode"] == rule["config"]["productCode"]


def test_old_url_does_not_exist(packages):
    (package_id, version_id), _ = packages
    r = requests.post(f"{API}/packages/{package_id}/versions/{version_id}/detection-rules", headers=_admin(),
                      json={"type": "msi", "config": {}}, timeout=10)
    assert r.status_code in (404, 405)


def test_version_of_another_package_is_404(packages):
    (package_id, _), (_, other_version) = packages
    r = requests.post(f"{API}/packages/{package_id}/versions/{other_version}/rules", headers=_admin(),
                      json={"type": "file", "config": {"path": "C:/x.exe"}}, timeout=10)
    assert r.status_code == 404
    r = requests.post(f"{API}/packages/{package_id}/versions/{uuid.uuid4()}/rules", headers=_admin(),
                      json={"type": "file", "config": {}}, timeout=10)
    assert r.status_code == 404


@pytest.mark.parametrize("body", [
    {"type": "exe", "config": {}},
    {"config": {}},
    {"type": "msi", "config": "productCode"},
    {"type": "msi", "config": {}, "operator": "XOR"},
    {"type": "msi", "config": {}, "order": 0},
    {"type": "msi", "config": {}, "order": "1"},
])
def test_bad_rules_are_400(packages, body):
    (package_id, version_id), _ = packages
    r = requests.post(f"{API}/packages/{package_id}/versions/{version_id}/rules", headers=_admin(), json=body, timeout=10)
    assert r.status_code == 400, r.text


def test_bad_ids_are_422(packages):
    (package_id, _), _ = packages
    r = requests.post(f"{API}/packages/{package_id}/versions/not-a-uuid/rules", headers=_admin(),
                      json={"type": "msi", "config": {}}, timeout=10)
    assert r.status_code == 422


def test_agent_key_cannot_add_rules(packages):
    (package_id, version_id), _ = packages
    r = requests.post(f"{API}/packages/{package_id}/versions/{version_id}/rules",
                      headers={"X-API-Key": os.getenv("INVENTORY_API_KEY", "")},
                      json={"type": "msi", "config": {}}, timeout=10)
    assert r.status_code == 403
