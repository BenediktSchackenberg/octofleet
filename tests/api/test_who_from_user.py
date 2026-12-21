"""Who did it is the signed-in user (auth.creator), never a name the request sends: group members, legal holds,
promotion approvals and the UI audit log took it from the body (the Add devices dialog always sent "admin"; one user
could approve a promotion several times under different names)."""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
AGENT = {"X-API-Key": os.getenv("INVENTORY_API_KEY", ""), "Content-Type": "application/json"}
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}
SPOOF = "someone-else"


def call(method, path, expect=200, **kw):
    r = requests.request(method, f"{API}{path}", headers=ADMIN, timeout=15, **kw)
    assert r.status_code == expect, f"{method} {path}: {r.status_code} {r.text}"
    return r.json() if r.content else None


@pytest.fixture(scope="module")
def me():
    return call("GET", "/auth/me")


@pytest.fixture(scope="module")
def node():
    hostname = f"who-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API}/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "hardware": {"cpu": {"name": "Test CPU", "cores": 2}}})
    assert r.status_code == 200, r.text
    return call("GET", f"/nodes/{hostname}")["id"]


def test_a_group_member_is_assigned_by_the_signed_in_user(node, me):
    gid = call("POST", "/groups", json={"name": f"who-{uuid.uuid4().hex[:6]}"})["group"]["id"]
    try:
        call("POST", f"/groups/{gid}/members", json={"nodeIds": [node], "assignedBy": SPOOF})
        mine = [g for g in call("GET", f"/devices/{node}/groups")["groups"] if str(g["id"]) == gid]
        assert [g["assigned_by"] for g in mine] == [me["username"]]
    finally:
        call("DELETE", f"/groups/{gid}/members", json={"nodeIds": [node]})
        requests.delete(f"{API}/groups/{gid}", headers=ADMIN, timeout=15)


def test_a_legal_hold_is_created_by_the_signed_in_user(me):
    name = f"who-hold-{uuid.uuid4().hex[:6]}"
    hold = call("POST", "/security/retention/holds", json={"name": name, "reason": "test", "createdBy": SPOOF})
    assert hold.get("created_by") == me["username"], hold


def test_the_ui_audit_log_names_the_signed_in_user_as_actor(me):
    row = call("POST", "/security/audit-log", json={"actor": SPOOF, "action": "who-test", "objectType": "test"})
    assert row["actor_user_id"] not in (None, SPOOF), row
    assert str(row["actor_user_id"]) == str(me["id"]), row
