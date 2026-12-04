"""Security policies: bad input is a 4xx (it was a KeyError/500 for a missing name and a 500 for a
non-UUID ID), the creator is the logged-in user."""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


def create(**body):
    return requests.post(f"{API}/security/policies", headers=ADMIN, json=body, timeout=10)


def test_create_toggle_delete():
    r = create(name=f"api-test-policy-{uuid.uuid4().hex[:8]}", severity="high", definition={"a": 1}, created_by="someone-else")
    assert r.status_code == 200, r.text
    policy = r.json()
    assert policy["created_by"] == "admin"
    r = requests.put(f"{API}/security/policies/{policy['id']}", headers=ADMIN, json={"enabled": False}, timeout=10)
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["version"] == policy["version"] + 1
    assert requests.delete(f"{API}/security/policies/{policy['id']}", headers=ADMIN, timeout=10).status_code == 200
    assert requests.delete(f"{API}/security/policies/{policy['id']}", headers=ADMIN, timeout=10).status_code == 404


@pytest.mark.parametrize("body", [
    {}, {"name": ""}, {"name": "x", "severity": "urgent"}, {"name": "x", "definition": "{}"},
    {"name": "x", "enabled": "yes"}, {"name": "x", "description": 5},
    {"name": "x", "severity": []},
])
def test_bad_policies_are_400(body):
    assert create(**body).status_code == 400


def test_body_that_is_not_an_object_is_400():
    assert requests.post(f"{API}/security/policies", headers=ADMIN, json=[1], timeout=10).status_code == 400
    r = requests.post(f"{API}/security/policies", headers={**ADMIN, "Content-Type": "application/json"}, data="{", timeout=10)
    assert r.status_code == 400


@pytest.mark.parametrize("method", ["put", "delete"])
def test_bad_or_unknown_ids(method):
    call = getattr(requests, method)
    kwargs = {"json": {"enabled": True}} if method == "put" else {}
    assert call(f"{API}/security/policies/not-a-uuid", headers=ADMIN, timeout=10, **kwargs).status_code == 422
    assert call(f"{API}/security/policies/{uuid.uuid4()}", headers=ADMIN, timeout=10, **kwargs).status_code == 404
