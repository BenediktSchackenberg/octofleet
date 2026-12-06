"""GET /api/v1/jobs/{job_id}/instances/{instance_id}/logs: one run's history (job_logs), oldest first,
at most the newest 200 lines, 404 for anything that is not a run of that job."""
import os
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}


def register_node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = f"run-logs-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname,
                            "hardware": {"cpu": {"name": "Test CPU", "cores": 2}, "ram": {"totalGB": 4}}})
    assert r.status_code == 200, r.text
    return hostname, requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10).json()["id"]


@pytest.fixture
def node():
    return register_node()


def create_job(node_uuid):
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "run logs test", "targetType": "device", "targetId": node_uuid,
        "commandType": "script", "commandData": {"script": "echo hi"}})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def instance_of(hostname, job_id):
    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return next(j["instanceId"] for j in r.json()["jobs"] if str(j["jobId"]) == job_id)


def logs(job_id, instance_id, expect=200):
    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}/instances/{instance_id}/logs", headers=HEADERS, timeout=10)
    assert r.status_code == expect, r.text
    return r.json()


def start(instance_id):
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/start", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text


def result(instance_id, status="success", exit_code=0):
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/result", headers=HEADERS, timeout=10,
                      json={"status": status, "exitCode": exit_code, "stdout": "hi"})
    assert r.status_code == 200, r.text


def retry(instance_id):
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/retry", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text


def test_steps_of_a_run_in_order(node):
    hostname, node_uuid = node
    job_id = create_job(node_uuid)
    instance_id = instance_of(hostname, job_id)
    assert logs(job_id, instance_id) == {"logs": [], "total": 0, "limit": 200, "truncated": False}
    start(instance_id)
    result(instance_id, "failed", 3)
    retry(instance_id)
    body = logs(job_id, instance_id)
    assert [(line["level"], line["message"]) for line in body["logs"]] == [
        ("info", "Job execution started"), ("error", "Job completed: exit_code=3"), ("info", "Job manually retried")]
    assert body["total"] == 3 and body["truncated"] is False
    times = [line["timestamp"] for line in body["logs"]]
    assert times == sorted(times) and all(times)


def test_at_most_the_newest_200_lines(node):
    """a run retried again and again: the newest 200 lines, oldest of them first, and the answer says so"""
    hostname, node_uuid = node
    job_id = create_job(node_uuid)
    instance_id = instance_of(hostname, job_id)
    start(instance_id)
    for _ in range(105):  # each round: completed + retried
        result(instance_id, "failed", 1)
        retry(instance_id)
    result(instance_id, "success", 0)
    body = logs(job_id, instance_id)
    assert body["total"] == 1 + 105 * 2 + 1 and body["truncated"] is True and len(body["logs"]) == 200
    assert body["logs"][-1]["message"] == "Job completed: exit_code=0"
    # the oldest lines are the ones left out: the start is not there
    assert all(line["message"] != "Job execution started" for line in body["logs"])
    times = [line["timestamp"] for line in body["logs"]]
    assert times == sorted(times)


def test_a_run_of_another_job_is_404(node):
    hostname, node_uuid = node
    job_a, job_b = create_job(node_uuid), create_job(node_uuid)
    run_b = instance_of(hostname, job_b)
    start(run_b)
    body = logs(job_a, run_b, expect=404)
    assert "JOB_INSTANCE_NOT_FOUND" in str(body)
    assert logs(job_b, run_b)["total"] == 1


@pytest.mark.parametrize("job,instance,what", [
    ("unknown", "valid", "'JOB_NOT_FOUND'"), ("not-a-uuid", "valid", "'JOB_NOT_FOUND'"),
    ("valid", "unknown", "JOB_INSTANCE_NOT_FOUND"), ("valid", "not-a-uuid", "JOB_INSTANCE_NOT_FOUND"),
    ("valid", "' OR 1=1 --", "JOB_INSTANCE_NOT_FOUND")])
def test_unknown_or_malformed_ids_are_404(node, job, instance, what):
    hostname, node_uuid = node
    job_id = create_job(node_uuid)
    instance_id = instance_of(hostname, job_id)
    j = {"valid": job_id, "unknown": str(uuid.uuid4())}.get(job, job)
    i = {"valid": instance_id, "unknown": str(uuid.uuid4())}.get(instance, instance)
    body = logs(j, i, expect=404)
    assert what in str(body), body


def test_job_details_do_not_carry_the_logs(node):
    """GET /jobs/{id} stays as it was: no history per run (a job for 10,000 nodes)"""
    hostname, node_uuid = node
    job_id = create_job(node_uuid)
    start(instance_of(hostname, job_id))
    detail = requests.get(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, timeout=10).json()
    assert all("logs" not in run for run in detail["instances"])


def test_needs_a_signed_in_user(node):
    hostname, node_uuid = node
    job_id = create_job(node_uuid)
    instance_id = instance_of(hostname, job_id)
    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}/instances/{instance_id}/logs", timeout=10)
    assert r.status_code == 401, r.text
    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}/instances/{instance_id}/logs", headers={"X-API-Key": API_KEY}, timeout=10)
    assert r.status_code in (401, 403), r.text
