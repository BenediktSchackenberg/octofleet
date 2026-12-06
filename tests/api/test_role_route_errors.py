"""Role and user routes answer 4xx for bad input: an id that is not a UUID (400), a role name that is
taken or built-in (409) or too long (400), and the group-scope routes on a server without group-scoped roles (501
for assign/remove, an empty list) - instead of a server error."""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"


def admin():
    return {"Authorization": f"Bearer {os.environ.get('TEST_ADMIN_TOKEN', '')}"}


def call(method, path, **kw):
    return requests.request(method, f"{API}{path}", headers=admin(), timeout=15, **kw)


def new_role(name=None):
    name = name or f"ci-err-{uuid.uuid4().hex[:8]}"
    r = call("POST", "/roles", json={"name": name, "permissions": ["nodes:read"]})
    assert r.status_code == 200, r.text
    return name, r.json()["id"]


@pytest.mark.parametrize("method,path", [
    ("GET", "/roles/nope"), ("PUT", "/roles/nope"), ("DELETE", "/roles/nope"), ("GET", "/roles/nope/users"),
    ("GET", "/users/nope/scopes"), ("POST", "/users/nope/roles/viewer"), ("DELETE", "/users/nope/roles/viewer"),
    ("PUT", "/users/nope"), ("DELETE", "/users/nope"),
    ("POST", "/roles/nope/scopes"), ("DELETE", "/roles/nope/scopes/nope"),
])
def test_an_id_that_is_not_a_uuid_is_400(method, path):
    r = call(method, path, json={"description": "x", "display_name": "x", "user_id": "nope"})
    assert r.status_code == 400, (method, path, r.status_code, r.text)


def test_a_taken_role_name_is_409_on_create_and_rename():
    taken, _ = new_role()
    assert call("POST", "/roles", json={"name": taken, "permissions": []}).status_code == 409
    _, rid = new_role()
    assert call("PUT", f"/roles/{rid}", json={"name": taken}).status_code == 409
    # renaming a role to its own name is no conflict
    own, oid = new_role()
    assert call("PUT", f"/roles/{oid}", json={"name": own}).status_code == 200


@pytest.mark.parametrize("name", ["admin", "operator", "viewer", "auditor"])
def test_a_built_in_role_name_is_409_with_its_reason(name):
    # it was 403 "Cannot create a role with greater permissions", also for a role without permissions
    r = call("POST", "/roles", json={"name": name, "permissions": []})
    assert r.status_code == 409, r.text
    assert "built-in" in r.json()["detail"]
    _, rid = new_role()
    r = call("PUT", f"/roles/{rid}", json={"name": name})
    assert r.status_code == 409, r.text
    assert "built-in" in r.json()["detail"]


@pytest.mark.parametrize("name", ["x" * 51, "", "   "])
def test_a_role_name_must_have_1_to_50_characters(name):
    assert call("POST", "/roles", json={"name": name, "permissions": []}).status_code == 400
    _, rid = new_role()
    assert call("PUT", f"/roles/{rid}", json={"name": name}).status_code == 400


def test_group_scoped_roles_are_refused_not_a_server_error():
    _, rid = new_role()
    me = call("GET", "/auth/me").json()["id"]
    r = call("POST", f"/roles/{rid}/scopes", json={"user_id": me, "group_id": None})
    assert r.status_code == 501, r.text
    assert call("DELETE", f"/roles/{rid}/scopes/{uuid.uuid4()}").status_code == 501
    r = call("GET", f"/users/{me}/scopes")
    assert r.status_code == 200 and r.json() == {"scopes": []}


def test_unknown_ids_are_404():
    rid = str(uuid.uuid4())
    for method, path in (("GET", f"/roles/{rid}"), ("PUT", f"/roles/{rid}"), ("DELETE", f"/roles/{rid}"),
                         ("PUT", f"/users/{rid}"), ("DELETE", f"/users/{rid}")):
        assert call(method, path, json={"description": "x", "display_name": "x"}).status_code == 404, (method, path)


def test_a_seeded_system_role_name_is_409():
    # deployer is a stored system role, not a built-in one: its name is taken
    assert call("POST", "/roles", json={"name": "deployer", "permissions": []}).status_code == 409
