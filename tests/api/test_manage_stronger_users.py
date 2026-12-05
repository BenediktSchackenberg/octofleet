"""A user manager (users:write, no administrator) may manage accounts with the same or fewer permissions,
but not an account that holds a permission the manager lacks: resetting its password would let the
manager sign in with that account's rights."""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"


def admin():
    return {"Authorization": f"Bearer {os.environ.get('TEST_ADMIN_TOKEN', '')}"}


def call(method, path, headers, **kw):
    return requests.request(method, f"{API}{path}", headers=headers, timeout=15, **kw)


def make_role(permissions):
    name = f"ci-mgr-{uuid.uuid4().hex[:8]}"
    r = call("POST", "/roles", admin(), json={"name": name, "permissions": permissions})
    assert r.status_code == 200, r.text
    return name


def make_user(role_name):
    name, password = f"mgr-{uuid.uuid4().hex[:8]}", f"Mgr-{uuid.uuid4().hex[:10]}9!"
    r = call("POST", "/users", admin(), json={"username": name, "password": password})
    assert r.status_code == 200, r.text
    uid = r.json()["id"]
    assert call("POST", f"/users/{uid}/roles/{role_name}", admin()).status_code == 200
    return uid, name, password


def login(name, password):
    r = call("POST", "/auth/login", {}, json={"username": name, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def manager():
    role = make_role(["users:read", "users:write", "nodes:read"])
    _, name, password = make_user(role)
    return login(name, password)


@pytest.fixture(scope="module")
def stronger_role():
    return make_role(["nodes:read", "settings:write"])


@pytest.fixture(scope="module")
def weaker_role():
    return make_role(["nodes:read"])


def test_manager_cannot_reset_the_password_of_a_stronger_account(manager, stronger_role):
    uid, name, password = make_user(stronger_role)
    new = f"Taken-{uuid.uuid4().hex[:8]}9!"
    r = call("POST", f"/users/{uid}/password", manager, json={"new_password": new, "must_change_password": False})
    assert r.status_code == 403, r.text
    # the account keeps its password
    assert call("POST", "/auth/login", {}, json={"username": name, "password": password}).status_code == 200
    assert call("POST", "/auth/login", {}, json={"username": name, "password": new}).status_code == 401


@pytest.mark.parametrize("method,path,body", [
    ("PUT", "/users/{uid}", {"is_active": False}),
    ("DELETE", "/users/{uid}", None),
    ("DELETE", "/users/{uid}/roles/{role}", None),
    ("POST", "/users/{uid}/roles/{weak}", None),
])
def test_manager_cannot_change_a_stronger_account(manager, stronger_role, weaker_role, method, path, body):
    uid, _, _ = make_user(stronger_role)
    url = path.format(uid=uid, role=stronger_role, weak=weaker_role)
    assert call(method, url, manager, json=body).status_code == 403
    users = call("GET", "/users", admin()).json()["users"]
    target = next(u for u in users if u["id"] == uid)
    assert target["is_active"] is True and target["roles"] == [stronger_role]


def test_manager_still_manages_accounts_within_their_own_permissions(manager, weaker_role):
    uid, name, _ = make_user(weaker_role)
    new = f"Reset-{uuid.uuid4().hex[:8]}9!"
    r = call("POST", f"/users/{uid}/password", manager, json={"new_password": new, "must_change_password": True})
    assert r.status_code == 200, r.text
    assert call("PUT", f"/users/{uid}", manager, json={"display_name": "Renamed"}).status_code == 200
    assert call("DELETE", f"/users/{uid}/roles/{weaker_role}", manager).status_code == 200
    assert call("DELETE", f"/users/{uid}", manager).status_code == 200


def test_unknown_account_is_404_not_403(manager):
    r = call("PUT", f"/users/{uuid.uuid4()}", manager, json={"display_name": "x"})
    assert r.status_code == 404, r.text
