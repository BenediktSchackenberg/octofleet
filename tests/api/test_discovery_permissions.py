"""Discovery has its own permissions: discovery:read sees the Discovered list and Settings -> Discovery,
discovery:manage changes them, discovery:push installs agents. settings:* and nodes:* no longer reach discovery. And
the probe API: up to a /16, never a range in the exclude list, one probe of a range at a time, cancel and resume."""
import os
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
ADMIN = {"X-API-Key": os.getenv("INVENTORY_API_KEY") or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
         "Content-Type": "application/json"}
API = f"{API_URL}/api/v1"


def user_with(permissions):
    """A user whose only role is a custom role with exactly these permissions"""
    role = f"disc-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API}/roles", headers=ADMIN, timeout=10, json={"name": role, "description": "test", "permissions": permissions})
    assert r.status_code in (200, 201, 202), r.text
    name, password = f"disc-{uuid.uuid4().hex[:8]}", f"Dp-{uuid.uuid4().hex[:10]}9!"
    r = requests.post(f"{API}/users", headers=ADMIN, json={"username": name, "password": password}, timeout=10)
    assert r.status_code in (200, 201, 202), r.text
    assert requests.post(f"{API}/users/{r.json()['id']}/roles/{role}", headers=ADMIN, timeout=10).status_code == 200
    login = requests.post(f"{API}/auth/login", json={"username": name, "password": password}, timeout=10)
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}", "Content-Type": "application/json"}


def test_discovery_permissions_are_offered_for_roles():
    r = requests.get(f"{API}/permissions/all", headers=ADMIN, timeout=10)
    assert r.status_code == 200, r.text
    offered = str(r.json())
    for permission in ("discovery:read", "discovery:manage", "discovery:push"):
        assert permission in offered
    assert "nodes:push" not in offered  # checked by no route any more: discovery:push


def test_read_sees_manage_changes_settings_and_nodes_do_not_reach_discovery():
    reader = user_with(["discovery:read"])
    assert requests.get(f"{API}/discovered", headers=reader, timeout=10).status_code == 200
    assert requests.get(f"{API}/discovery/probes", headers=reader, timeout=10).status_code == 200
    assert requests.put(f"{API}/discovery/probes/settings", headers=reader, timeout=10,
                        json={"enabled": False, "rate": 10, "concurrency": 20, "maxRunMinutes": 240, "exclude": [], "window": None}).status_code == 403
    assert requests.get(f"{API}/client-push/jobs", headers=reader, timeout=10).status_code == 200
    assert requests.post(f"{API}/client-push/manual", headers=reader, timeout=10, json={}).status_code == 403

    others = user_with(["settings:read", "settings:write", "nodes:read", "nodes:write"])
    assert requests.get(f"{API}/discovered", headers=others, timeout=10).status_code == 403
    assert requests.get(f"{API}/discovery/probes", headers=others, timeout=10).status_code == 403
    assert requests.get(f"{API}/discovered/export", headers=others, timeout=10).status_code == 403
    assert requests.get(f"{API}/discovered/export", headers=reader, timeout=30).status_code == 200

    manager = user_with(["discovery:read", "discovery:manage"])
    current = requests.get(f"{API}/discovery/probes", headers=manager, timeout=10).json()
    body = {k: current[k] for k in ("enabled", "rate", "concurrency", "maxRunMinutes", "exclude", "window")}
    assert requests.put(f"{API}/discovery/probes/settings", headers=manager, timeout=10, json=body).status_code == 200


def test_row_actions_and_their_settings_need_manage_and_an_install_command_needs_push():
    """discovery:read sees the summary, the miss settings and the ignore-rule preview, but changes nothing on a row;
    discovery:manage changes rows but cannot create an install command (an enrollment token); discovery:push can.
    An unknown row is 404 after the permission check, never a 403 for those who may."""
    row = uuid.uuid4()
    reader = user_with(["discovery:read"])
    manager = user_with(["discovery:read", "discovery:manage"])
    pusher = user_with(["discovery:read", "discovery:push"])
    assert requests.get(f"{API}/discovered/summary", headers=reader, timeout=10).status_code == 200
    settings = requests.get(f"{API}/discovery/miss-settings", headers=reader, timeout=10)
    assert settings.status_code == 200
    assert requests.post(f"{API}/discovery/ignore-rules/preview", headers=reader, timeout=10,
                         json={"cidr": "10.231.6.0/24"}).status_code == 200
    writes = [("put", "/discovery/miss-settings", settings.json()), ("post", "/discovered/bulk", {"keys": [f"host:{row}"], "action": "unmanaged"}),
              ("patch", f"/discovered/host/{row}/unmanaged", {"unmanaged": True}), ("patch", f"/discovered/host/{row}/kind", {"kind": "printer"})]
    for method, path, body in writes:
        assert getattr(requests, method)(f"{API}{path}", headers=reader, timeout=10, json=body).status_code == 403, path
        assert getattr(requests, method)(f"{API}{path}", headers=manager, timeout=10, json=body).status_code != 403, path
    for who, expected in ((reader, True), (manager, True), (pusher, False)):
        r = requests.post(f"{API}/discovered/host/{row}/install-request", headers=who, timeout=10, json={"platform": "windows"})
        assert (r.status_code == 403) == expected, r.status_code
        r = requests.delete(f"{API}/discovered/host/{row}/install-request", headers=who, timeout=10)
        assert (r.status_code == 403) == expected, r.status_code


@pytest.fixture
def probing():
    before = requests.get(f"{API}/discovery/probes", headers=ADMIN, timeout=10).json()
    body = {k: before[k] for k in ("enabled", "rate", "concurrency", "maxRunMinutes", "exclude", "window")}
    # a window that is never open: queued probes wait, nothing is sent from the test stack
    closed = {"start": "00:00", "end": "00:01", "days": [7], "timezone": "UTC"}
    r = requests.put(f"{API}/discovery/probes/settings", headers=ADMIN, timeout=10,
                     json={**body, "enabled": True, "exclude": ["10.231.5.0/24"], "window": closed})
    assert r.status_code == 200, r.text
    jobs = []
    yield jobs
    for job in jobs:
        requests.post(f"{API}/discovery/probes/{job}/cancel", headers=ADMIN, timeout=10)
    requests.put(f"{API}/discovery/probes/settings", headers=ADMIN, timeout=10, json=body)


def queue(cidr, jobs):
    """Queue a probe; a queued job is cancelled at the end, even when an assertion fails first"""
    r = requests.post(f"{API}/discovery/probes", headers=ADMIN, timeout=10, json={"cidr": cidr})
    if r.status_code < 300:
        jobs.append(r.json()["id"])
    return r


def test_a_16_is_queued_a_15_and_an_excluded_range_are_not_and_one_probe_per_range(probing):
    r = queue("10.231.0.0/16", probing)
    assert r.status_code in (200, 201, 202), r.text
    assert queue("10.232.0.0/15", probing).status_code == 400
    excluded = queue("10.231.5.0/25", probing)
    assert excluded.status_code == 400 and "exclude" in excluded.text.lower()
    overlap = queue("10.231.9.0/24", probing)
    assert overlap.status_code == 409, overlap.text
    listed = next(j for j in requests.get(f"{API}/discovery/probes", headers=ADMIN, timeout=10).json()["jobs"] if j["id"] == probing[0])
    assert listed["status"] == "queued" and listed["progress"] == {"done": 0, "of": 65534}


def test_cancel_then_resume(probing):
    r = queue("10.233.0.0/24", probing)
    assert r.status_code in (200, 201, 202), r.text
    job = r.json()["id"]
    assert requests.post(f"{API}/discovery/probes/{job}/cancel", headers=ADMIN, timeout=10).json()["status"] == "cancelled"
    assert requests.post(f"{API}/discovery/probes/{job}/resume", headers=ADMIN, timeout=10).json()["status"] == "queued"


def test_settings_are_validated():
    current = requests.get(f"{API}/discovery/probes", headers=ADMIN, timeout=10).json()
    body = {k: current[k] for k in ("enabled", "rate", "concurrency", "maxRunMinutes", "exclude", "window")}
    for bad in ({"rate": 0}, {"concurrency": 5000}, {"exclude": ["not-a-network"]},
                {"window": {"start": "22:00", "end": "05:00", "days": [8], "timezone": "UTC"}},
                {"window": {"start": "22:00", "end": "05:00", "days": [1], "timezone": "Mars/Base"}}):
        r = requests.put(f"{API}/discovery/probes/settings", headers=ADMIN, timeout=10, json={**body, **bad})
        assert r.status_code in (400, 422), (bad, r.status_code, r.text)
