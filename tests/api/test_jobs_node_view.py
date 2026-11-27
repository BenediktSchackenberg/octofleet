"""The Jobs list per node shows each job's state on that node, the job page reads its runs one page at a
time, and a job's failed runs can be retried at once."""
import os
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}


def make_node(prefix):
    hostname = f"{prefix}-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname,
                            "hardware": {"cpu": {"name": "Test CPU", "cores": 2}, "ram": {"totalGB": 4}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return hostname, r.json()["id"]


def create_job(name, target_type, target_id=None):
    body = {"name": name, "targetType": target_type, "commandType": "script", "commandData": {"script": "true"}}
    if target_id:
        body["targetId"] = target_id
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json=body)
    assert r.status_code == 200, r.text
    return str(r.json()["id"])


def get_job(job_id, **params):
    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, params=params, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def report(job_id, node_uuid, success):
    instance = next(i for i in get_job(job_id)["instances"] if i["node_id"] == node_uuid)
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance['id']}/result", headers=HEADERS, timeout=10,
                      json={"success": success, "status": "success" if success else "failed",
                            "exitCode": 0 if success else 3, "stdout": "", "stderr": "" if success else "disk full\nmore"})
    assert r.status_code == 200, r.text


def jobs_for(node, **params):
    r = requests.get(f"{API_URL}/api/v1/jobs", headers=HEADERS, params={"node": node, **params}, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def two_nodes():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    return make_node("jobs-view-a"), make_node("jobs-view-b")


def test_node_view_shows_the_nodes_own_run(two_nodes):
    (host_a, uuid_a), (host_b, uuid_b) = two_nodes
    job = create_job(f"node view {uuid.uuid4().hex[:6]}", "all")
    report(job, uuid_a, False)
    report(job, uuid_b, True)

    a = jobs_for(host_a, since_hours=1)
    assert a["node"] == {"id": uuid_a, "node_id": host_a, "hostname": host_a}
    row = next(j for j in a["jobs"] if str(j["job_id"]) == job)
    assert row["node_result"]["status"] == "failed"
    assert row["node_result"]["exit_code"] == 3
    assert row["node_result"]["error"].startswith("disk full")
    assert row["total_instances"] >= 2 and row["failed"] >= 1  # the fleet's counts are still there
    assert a["counts"]["failed"] >= 1

    # on node B the same job succeeded: not in its failed jobs, but in its successful ones
    b_failed = jobs_for(host_b, status="failed", since_hours=1)
    assert job not in [str(j["job_id"]) for j in b_failed["jobs"]]
    b_ok = jobs_for(host_b, status="success", since_hours=1)
    row_b = next(j for j in b_ok["jobs"] if str(j["job_id"]) == job)
    assert row_b["node_result"]["status"] == "success" and row_b["node_result"]["error"] is None
    assert set(b_ok["counts"]) == {"total", "running", "pending", "success", "failed", "cancelled"}

    # failed on A, with the time and error of that failure (newest failure first)
    a_failed = jobs_for(host_a, status="failed", since_hours=1)
    first = a_failed["jobs"][0]
    assert str(first["job_id"]) == job and first["last_error"].startswith("disk full")


def test_job_page_reads_one_page_of_runs_with_counts(two_nodes):
    (host_a, uuid_a), (host_b, uuid_b) = two_nodes
    job = create_job("runs page", "all")
    report(job, uuid_a, False)
    report(job, uuid_b, True)

    everything = get_job(job)  # without limit: all runs, oldest first, as before
    assert "instances_total" not in everything
    counts = everything["instance_counts"]
    assert counts["total"] == len(everything["instances"]) >= 2
    assert counts["failed"] >= 1 and counts["success"] >= 1
    assert {i["hostname"] for i in everything["instances"]} >= {host_a, host_b}

    page = get_job(job, limit=1)
    assert len(page["instances"]) == 1 and page["instances_total"] == counts["total"]
    assert page["instances"][0]["status"] == "failed"  # failed first

    failed = get_job(job, limit=50, instance_status="failed")
    assert failed["instances_total"] == counts["failed"]
    assert all(i["status"] == "failed" for i in failed["instances"])
    assert get_job(job, limit=50, offset=counts["total"])["instances"] == []

    r = requests.get(f"{API_URL}/api/v1/jobs/{job}", headers=HEADERS, params={"instance_status": "nope"}, timeout=10)
    assert r.status_code == 400


def test_job_page_names_the_target(two_nodes):
    (host_a, uuid_a), _ = two_nodes
    job = create_job("target name", "device", uuid_a)
    assert get_job(job)["target_name"] == host_a
    assert get_job(create_job("target all", "all"))["target_name"] is None


def test_retry_failed_runs(two_nodes):
    (_, uuid_a), (_, uuid_b) = two_nodes
    job = create_job("retry failed", "all")
    report(job, uuid_a, False)
    report(job, uuid_b, True)
    before = get_job(job)["instance_counts"]

    r = requests.post(f"{API_URL}/api/v1/jobs/{job}/retry-failed", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["retried"] == before["failed"]
    after = get_job(job)
    assert after["instance_counts"]["failed"] == 0
    assert after["instance_counts"]["success"] == before["success"]
    retried = next(i for i in after["instances"] if i["node_id"] == uuid_a)
    assert retried["status"] == "pending" and retried["stderr"] is None and retried["exit_code"] is None

    # nothing left to retry
    assert requests.post(f"{API_URL}/api/v1/jobs/{job}/retry-failed", headers=HEADERS, timeout=10).json()["retried"] == 0
    r = requests.post(f"{API_URL}/api/v1/jobs/{uuid.uuid4()}/retry-failed", headers=HEADERS, timeout=10)
    assert r.status_code == 404
