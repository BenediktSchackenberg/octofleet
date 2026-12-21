"""C8-16: the agent runs one job at a time - a job of a node that waits behind the job its agent runs now says which
(GET /jobs/{id} `waits_behind` per run, GET /jobs?node= `node_result.waits_behind`, GET /jobs `behind` per job), and the
note is gone when it runs. The agent is simulated through the agent API (invented names)."""
import os
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}
AGENT = {"X-API-Key": API_KEY or "", "Content-Type": "application/json"}


@pytest.fixture
def node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = f"qnode-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname,
                            "system": {"os": {"name": "Microsoft Windows Server 2022 Standard"}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return hostname, r.json()["id"]


def create(node_uuid, name, command_type, command_data):
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": name, "targetType": "device", "targetId": node_uuid, "commandType": command_type,
        "commandData": command_data})
    assert r.status_code == 200, r.text
    return str(r.json()["id"])


def poll(hostname):
    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{hostname}", headers=AGENT, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["jobs"]


def start(instance_id):
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/start", headers=AGENT, timeout=10)
    assert r.status_code == 200 and r.json()["status"] == "running", r.text


def finish(instance_id):
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/result", headers=AGENT, timeout=10,
                      json={"success": True, "status": "success", "exitCode": 0, "stdout": "", "stderr": ""})
    assert r.status_code == 200, r.text


def run_of(job_id):
    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    (instance,) = r.json()["instances"]
    return instance


def node_row(hostname, job_id):
    r = requests.get(f"{API_URL}/api/v1/jobs", headers=HEADERS, params={"node": hostname}, timeout=10)
    assert r.status_code == 200, r.text
    return next(j for j in r.json()["jobs"] if str(j["job_id"]) == job_id)


def fleet_row(job_id, name):
    r = requests.get(f"{API_URL}/api/v1/jobs", headers=HEADERS, params={"q": name}, timeout=10)
    assert r.status_code == 200, r.text
    return next(j for j in r.json()["jobs"] if str(j["job_id"]) == job_id)


def approved_kb(hostname):
    """An update the node's search found, approved: installations name only approved updates"""
    kb = f"KB{uuid.uuid4().int % 9000000 + 1000000}"
    update = {"kb_id": kb, "title": f"2026-12 Cumulative Update ({kb})", "category": "security", "severity": "Critical",
              "update_id": str(uuid.uuid4())}
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=AGENT, timeout=10, json={
        "node_id": hostname, "scan": {"status": "succeeded", "source": "wsus"}, "patches": [update]})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/patches/catalog", headers=HEADERS, params={"search": kb}, timeout=10)
    entry = next(p for p in r.json()["items"] if p["kb_id"] == kb)
    r = requests.patch(f"{API_URL}/api/v1/patches/catalog/{entry['id']}/approve", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return kb


def test_a_job_behind_a_running_install_says_which_and_since_when_and_the_note_goes_when_it_runs(node):
    hostname, node_uuid = node
    tag = uuid.uuid4().hex[:6]
    install = create(node_uuid, f"updates {tag}", "patch_install",
                     {"kb_ids": [approved_kb(hostname)], "reboot_policy": "no_reboot"})
    # the agent fetches the installation and starts it; while it runs, it does not fetch again
    (handed,) = poll(hostname)
    start(handed["instanceId"])
    since = run_of(install)["started_at"]
    assert run_of(install)["waits_behind"] is None  # the running job waits behind nothing

    script = create(node_uuid, f"read-only check {tag}", "powershell", {"command": "Get-Service"})
    expected = {"instance_id": handed["instanceId"], "job_id": install, "job_name": f"updates {tag}",
                "command_type": "patch_install", "started_at": since}
    waiting = run_of(script)
    assert waiting["status"] == "pending" and waiting["waits_behind"] == expected
    assert waiting["waiting_reason"] is None  # not held by the server: it waits for the agent
    assert node_row(hostname, script)["node_result"]["waits_behind"] == expected
    assert node_row(hostname, install)["node_result"]["waits_behind"] is None
    assert fleet_row(script, f"read-only check {tag}")["behind"] == 1
    assert fleet_row(install, f"updates {tag}")["behind"] == 0

    # fetched by the agent (queued, next in its list) it still waits behind the installation
    (queued,) = poll(hostname)
    assert queued["jobId"] == script
    assert run_of(script)["status"] == "queued" and run_of(script)["waits_behind"] == expected

    # the installation ends, the script runs: no note any more
    finish(handed["instanceId"])
    assert run_of(script)["waits_behind"] is None
    start(queued["instanceId"])
    assert run_of(script)["waits_behind"] is None
    assert node_row(hostname, script)["node_result"]["waits_behind"] is None
    assert fleet_row(script, f"read-only check {tag}")["behind"] == 0


def test_two_waiting_jobs_wait_behind_the_one_that_runs_not_behind_each_other(node):
    hostname, node_uuid = node
    tag = uuid.uuid4().hex[:6]
    first = create(node_uuid, f"first {tag}", "inventory", {})
    (handed,) = poll(hostname)
    start(handed["instanceId"])
    second = create(node_uuid, f"second {tag}", "powershell", {"command": "Get-Date"})
    third = create(node_uuid, f"third {tag}", "inventory", {})
    for job in (second, third):
        behind = run_of(job)["waits_behind"]
        assert behind["job_id"] == first and behind["command_type"] == "inventory", behind
    finish(handed["instanceId"])
    assert run_of(second)["waits_behind"] is None and run_of(third)["waits_behind"] is None


def test_another_nodes_running_job_does_not_hold_this_one(node):
    hostname, node_uuid = node
    other_host = f"qnode-{uuid.uuid4().hex[:8]}"
    assert requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30,
                         json={"hostname": other_host, "nodeId": other_host,
                               "system": {"os": {"name": "Microsoft Windows Server 2022 Standard"}}}).status_code == 200
    other_uuid = requests.get(f"{API_URL}/api/v1/nodes/{other_host}", headers=HEADERS, timeout=10).json()["id"]
    busy = create(other_uuid, "busy elsewhere", "inventory", {})
    (handed,) = poll(other_host)
    start(handed["instanceId"])
    mine = create(node_uuid, "mine", "inventory", {})
    assert run_of(mine)["waits_behind"] is None
    finish(handed["instanceId"])
    assert run_of(busy)["status"] == "success"
