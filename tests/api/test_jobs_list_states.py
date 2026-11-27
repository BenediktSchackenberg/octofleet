"""The fleet Jobs list reads each job's state from its runs that are not successful: every state tab
with a time window works (Running with a window answered 500 before), a job without runs is never
successful, cancelled jobs count as cancelled, and pages do not overlap when jobs share a creation time."""
import os
import uuid

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}
STATES = ("running", "pending", "failed", "success", "cancelled")


def make_node():
    hostname = f"jobs-states-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "hardware": {"cpu": {"name": "Test CPU", "cores": 2}}})
    assert r.status_code == 200, r.text
    return hostname, requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10).json()["id"]


def create(name, target_type="device", target_id=None):
    body = {"name": name, "targetType": target_type, "commandType": "script", "commandData": {"script": "true"}}
    if target_id:
        body["targetId"] = target_id
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json=body)
    assert r.status_code == 200, r.text
    return str(r.json()["id"])


def jobs(**params):
    r = requests.get(f"{API_URL}/api/v1/jobs", headers=HEADERS, params={"limit": 200, **params}, timeout=10)
    assert r.status_code == 200, (params, r.text)
    return r.json()


def ids(data):
    return {str(j["job_id"]) for j in data["jobs"]}


def test_every_state_with_and_without_a_window():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname, node = make_node()
    for state in (None, *STATES):
        for hours in (None, 24, 168):
            params = {k: v for k, v in {"status": state, "since_hours": hours}.items() if v}
            fleet = jobs(**params)
            assert fleet["total"] == fleet["counts"][state or "total"]
            mine = jobs(node=hostname, **params)
            assert mine["total"] == mine["counts"][state or "total"]


def test_cancelled_and_jobs_without_runs():
    _, node = make_node()
    tag = uuid.uuid4().hex[:6]
    cancelled = create(f"states {tag} cancelled", "device", node)
    r = requests.delete(f"{API_URL}/api/v1/jobs/{cancelled}", headers=HEADERS, timeout=10)
    assert r.status_code == 200 and r.json()["status"] == "cancelled", r.text
    r = requests.post(f"{API_URL}/api/v1/groups", headers=HEADERS, timeout=10, json={"name": f"empty-{tag}"})
    assert r.status_code == 200, r.text
    empty = create(f"states {tag} empty", "group", r.json()["group"]["id"])

    q = f"states {tag}"
    assert ids(jobs(q=q, status="cancelled")) == {cancelled}
    assert ids(jobs(q=q, status="success")) == set()      # a job without runs is not successful
    data = jobs(q=q, since_hours=24)
    assert ids(data) == {cancelled, empty}
    assert data["counts"] == {"total": 2, "running": 0, "pending": 0, "success": 0, "failed": 0, "cancelled": 1}
    row = next(j for j in data["jobs"] if str(j["job_id"]) == empty)
    assert row["total_instances"] == 0


def test_pages_do_not_overlap():
    _, node = make_node()
    tag = uuid.uuid4().hex[:6]
    created = {create(f"paging {tag} {i}", "device", node) for i in range(7)}
    seen = []
    for offset in range(0, 7, 3):
        r = requests.get(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10,
                         params={"q": f"paging {tag}", "limit": 3, "offset": offset})
        seen += [str(j["job_id"]) for j in r.json()["jobs"]]
    assert len(seen) == 7 and set(seen) == created
