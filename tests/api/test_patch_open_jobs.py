"""GET /api/v1/patches/open-jobs/{node}: the node's unfinished update searches and installations.

The node page's Updates tab shows *Installing...* from this answer, so a reload, another browser tab or
another user sees an installation that is still running (before, only the page that started it knew).
"""
import os
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}
USER_ONLY = {"Authorization": HEADERS["Authorization"]}


def register_linux_node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = f"open-jobs-{uuid.uuid4().hex[:8]}"
    agent_id = f"agent-{hostname}"  # an agent ID that is not the hostname, as on real fleets
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": agent_id, "system": {"os": {"name": "Ubuntu 26.04 LTS"}},
        "updates": {"packageManager": "apt", "totalUpdates": 2, "securityUpdates": 0,
                    "release": {"id": f"open{uuid.uuid4().hex[:8]}", "versionId": "1"}, "updates": [
            {"name": "openssl", "newVersion": "3.5.1-1", "arch": "amd64", "installedVersion": "3.5.0-1",
             "repository": "open-updates", "security": False},
            {"name": "curl", "newVersion": "8.14.1-2", "arch": "amd64", "installedVersion": "8.14.1-1",
             "repository": "open-updates", "security": False},
        ]}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{agent_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return hostname, agent_id, r.json()["id"]


@pytest.fixture
def node():
    return register_linux_node()


def create_job(node_uuid, command_type, command_data, **extra):
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": f"open jobs test {command_type}", "targetType": "device", "targetId": node_uuid,
        "commandType": command_type, "commandData": command_data, **extra})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def install(node_uuid, packages):
    return create_job(node_uuid, "patch_install", {"packages": packages, "approveForNode": True, "timeout": 3600})


def open_jobs(ref, headers=HEADERS):
    r = requests.get(f"{API_URL}/api/v1/patches/open-jobs/{ref}", headers=headers, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["jobs"]


def poll(agent_id, job_id):
    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{agent_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return next(j["instanceId"] for j in r.json()["jobs"] if str(j["jobId"]) == job_id)


def start(instance_id):
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/start", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text


def result(instance_id, status="success"):
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/result", headers=HEADERS, timeout=10,
                      json={"status": status, "exitCode": 0 if status == "success" else 1, "stdout": "done"})
    assert r.status_code == 200, r.text


def test_installation_is_open_from_creation_to_result(node):
    """pending -> queued -> running is open, with what it installs; the result ends it"""
    _, agent_id, node_uuid = node
    job_id = install(node_uuid, ["openssl"])
    [job] = open_jobs(node_uuid)
    assert job["job_id"] == job_id and job["command_type"] == "patch_install" and job["status"] == "pending"
    assert job["items"] == ["openssl"] and job["all"] is False

    instance_id = poll(agent_id, job_id)
    assert job["instance_id"] == instance_id
    assert [j["status"] for j in open_jobs(node_uuid)] == ["queued"]
    start(instance_id)
    [job] = open_jobs(node_uuid)
    assert job["status"] == "running" and job["started_at"]

    result(instance_id)
    assert open_jobs(node_uuid) == []


def test_windows_installation_lists_its_kb_ids():
    hostname = f"open-jobs-win-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname, "system": {"os": {"name": "Microsoft Windows 11 Pro"}}})
    assert r.status_code == 200, r.text
    node_uuid = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10).json()["id"]
    kbs = [f"KB59{uuid.uuid4().int % 100000:05d}", f"KB59{uuid.uuid4().int % 100000:05d}"]
    job_id = create_job(node_uuid, "patch_install", {"kb_ids": kbs, "approveForNode": True, "timeout": 1800})
    [job] = open_jobs(node_uuid)
    assert job["job_id"] == job_id and job["items"] == list(dict.fromkeys(kbs)) and job["all"] is False


def test_failed_run_ends_it_too(node):
    _, agent_id, node_uuid = node
    job_id = install(node_uuid, ["curl"])
    instance_id = poll(agent_id, job_id)
    start(instance_id)
    result(instance_id, "failed")
    assert open_jobs(node_uuid) == []


def test_uuid_agent_id_and_hostname_answer_the_same(node):
    hostname, agent_id, node_uuid = node
    install(node_uuid, ["openssl", "curl"])
    by_uuid = open_jobs(node_uuid)
    assert len(by_uuid) == 1 and sorted(by_uuid[0]["items"]) == ["curl", "openssl"]
    assert open_jobs(agent_id) == by_uuid
    assert open_jobs(hostname) == by_uuid


def test_search_is_listed_other_job_types_and_nodes_are_not(node):
    _, _, node_uuid = node
    _, _, other_uuid = register_linux_node()
    scan_id = create_job(node_uuid, "patch_scan", {"timeout": 900})
    create_job(node_uuid, "script", {"script": "echo hi"})
    install(other_uuid, ["openssl"])
    jobs = open_jobs(node_uuid)
    assert [(j["job_id"], j["command_type"], j["items"], j["all"]) for j in jobs] == [(scan_id, "patch_scan", [], False)]


def test_newest_first(node):
    _, _, node_uuid = node
    first = create_job(node_uuid, "patch_scan", {"timeout": 900})
    second = install(node_uuid, ["curl"])
    assert [j["job_id"] for j in open_jobs(node_uuid)] == [second, first]


def test_pending_runs_the_agent_will_not_fetch_are_left_out(node):
    """scheduled later or expired: the agent poll does not hand them out, so nothing is installing"""
    _, _, node_uuid = node
    create_job(node_uuid, "patch_scan", {"timeout": 900}, scheduledAt="2099-01-01T00:00:00Z")
    create_job(node_uuid, "patch_scan", {"timeout": 900}, expiresAt="2000-01-01T00:00:00Z")
    assert open_jobs(node_uuid) == []


def test_cancelled_run_is_not_open(node):
    _, _, node_uuid = node
    job_id = install(node_uuid, ["openssl"])
    r = requests.delete(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert open_jobs(node_uuid) == []


def test_unknown_node_is_404():
    r = requests.get(f"{API_URL}/api/v1/patches/open-jobs/{uuid.uuid4()}", headers=HEADERS, timeout=10)
    assert r.status_code == 404, r.text
    r = requests.get(f"{API_URL}/api/v1/patches/open-jobs/no-such-node-{uuid.uuid4().hex[:6]}", headers=HEADERS, timeout=10)
    assert r.status_code == 404, r.text


def test_needs_a_signed_in_user(node):
    _, _, node_uuid = node
    r = requests.get(f"{API_URL}/api/v1/patches/open-jobs/{node_uuid}", timeout=10)
    assert r.status_code == 401, r.text
    # a user's token alone is enough (the page has no API key)
    assert open_jobs(node_uuid, USER_ONLY) == []
