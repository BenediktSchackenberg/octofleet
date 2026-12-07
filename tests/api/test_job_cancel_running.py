"""Cancel ends running instances; runs without a result fail after their deadline (job_upkeep).

The CI compose runs the upkeep every 2 s with a 2 s margin (JOB_UPKEEP_INTERVAL, JOB_RUN_MARGIN_SECONDS),
so a job with timeoutSeconds 1 times out within seconds.
"""
import os
import time
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}
CANCEL_NOTE = "Cancelled after the agent received it"
TIMEOUT_NOTE = "No result within the timeout"


def register_node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = f"job-cancel-test-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname,
                            "hardware": {"cpu": {"name": "Test CPU", "cores": 2}, "ram": {"totalGB": 4}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return hostname, r.json()["id"]


@pytest.fixture
def node():
    return register_node()


def create_job(node_uuid, timeout=300, command_data=None):
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "job cancel test", "targetType": "device", "targetId": node_uuid, "timeoutSeconds": timeout,
        "commandType": "script", "commandData": command_data or {"script": "Start-Sleep 600"},
    })
    assert r.status_code == 200, r.text
    return r.json()["id"]


def poll(hostname, job_id):
    """The agent's poll: hands the job out (queued); returns its instance id."""
    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return next(j["instanceId"] for j in r.json()["jobs"] if str(j["jobId"]) == job_id)


def start(instance_id):
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/start", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def running_job(hostname, node_uuid, **kw):
    job_id = create_job(node_uuid, **kw)
    instance_id = poll(hostname, job_id)
    assert start(instance_id)["status"] == "running"
    return job_id, instance_id


def instances(job_id):
    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return {str(i["id"]): i for i in r.json()["instances"]}


def wait_for(job_id, instance_id, status, seconds=30):
    deadline = time.time() + seconds
    while time.time() < deadline:
        instance = instances(job_id)[instance_id]
        if instance["status"] == status:
            return instance
        time.sleep(1)
    raise AssertionError(f"instance {instance_id} is {instance['status']}, not {status} after {seconds} s")


def cancel(job_id):
    r = requests.delete(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def test_cancel_ends_a_running_instance_with_a_note(node):
    hostname, node_uuid = node
    job_id, instance_id = running_job(hostname, node_uuid)

    body = cancel(job_id)
    assert body["status"] == "cancelled"
    assert body["instancesCancelled"] == 1
    assert (body["cancelledAtAgent"], body["cancelledWhileRunning"]) == (1, 1)
    assert body.get("instancesRunning", 0) == 0
    instance = instances(job_id)[instance_id]
    assert instance["status"] == "cancelled"
    assert CANCEL_NOTE in (instance.get("error_message") or "")
    assert instance.get("completed_at")

    # nothing open any more: the next delete removes the job
    assert cancel(job_id)["status"] == "deleted"


def test_cancel_counts_running_and_waiting_instances(node):
    hostname, node_uuid = node
    other_host, other_uuid = register_node()
    r = requests.post(f"{API_URL}/api/v1/groups", headers=HEADERS, timeout=10,
                      json={"name": f"cancel-test-{uuid.uuid4().hex[:8]}"})
    assert r.status_code in (200, 201), r.text
    group = r.json()["group"]["id"]
    try:
        r = requests.post(f"{API_URL}/api/v1/groups/{group}/members", headers=HEADERS, timeout=10,
                          json={"nodeIds": [node_uuid, other_uuid]})
        assert r.status_code in (200, 201), r.text
        r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
            "name": "job cancel group test", "targetType": "group", "targetId": group,
            "commandType": "script", "commandData": {"script": "Start-Sleep 600"}})
        assert r.status_code == 200, r.text
        job_id = r.json()["id"]
        start(poll(hostname, job_id))  # one node runs it, the other has not polled yet

        body = cancel(job_id)
        assert (body["instancesCancelled"], body["cancelledAtAgent"], body["cancelledWhileRunning"]) == (2, 1, 1)
        runs = instances(job_id).values()
        assert sorted(i["status"] for i in runs) == ["cancelled", "cancelled"]
        assert sorted(CANCEL_NOTE in (i.get("error_message") or "") for i in runs) == [False, True]
    finally:
        requests.delete(f"{API_URL}/api/v1/groups/{group}", headers=HEADERS, timeout=10)


def test_start_after_a_cancel_keeps_the_cancel(node):
    hostname, node_uuid = node
    job_id = create_job(node_uuid)
    instance_id = poll(hostname, job_id)  # handed out (queued), then cancelled before the agent starts it
    body = cancel(job_id)
    # the agent already has it and may still run it: counted and noted like a running one
    assert (body["cancelledAtAgent"], body["cancelledWhileRunning"]) == (1, 0)
    assert CANCEL_NOTE in (instances(job_id)[instance_id].get("error_message") or "")

    assert start(instance_id)["status"] == "cancelled"
    instance = instances(job_id)[instance_id]
    assert instance["status"] == "cancelled"
    assert not instance.get("started_at")  # it never ran here: no start time after its cancel


def test_a_result_for_a_run_cancelled_before_its_start_gets_its_times(node):
    hostname, node_uuid = node
    job_id = create_job(node_uuid)
    instance_id = poll(hostname, job_id)
    cancel(job_id)
    assert start(instance_id)["status"] == "cancelled"  # an older agent runs it anyway
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/result", headers=HEADERS, timeout=10,
                      json={"success": True, "exitCode": 0, "stdout": "ran anyway", "durationMs": 5000})
    assert r.status_code == 200, r.text
    instance = instances(job_id)[instance_id]
    assert (instance["status"], instance.get("duration_ms")) == ("success", 5000)
    assert instance.get("started_at") and instance["started_at"] < instance["completed_at"]


def test_a_result_after_a_cancel_is_stored(node):
    hostname, node_uuid = node
    job_id, instance_id = running_job(hostname, node_uuid)
    assert cancel(job_id)["cancelledWhileRunning"] == 1
    assert instances(job_id)[instance_id]["status"] == "cancelled"

    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/result", headers=HEADERS, timeout=10,
                      json={"success": True, "exitCode": 0, "stdout": "finished anyway"})
    assert r.status_code == 200, r.text
    instance = instances(job_id)[instance_id]
    assert instance["status"] == "success"
    assert instance.get("stdout") == "finished anyway"
    assert not instance.get("error_message")


def test_start_of_an_unknown_or_malformed_instance_is_404():
    for instance_id in (str(uuid.uuid4()), "not-a-uuid"):
        r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/start", headers=HEADERS, timeout=10)
        assert r.status_code == 404, r.text


def test_cancel_of_a_malformed_job_id_is_404():
    r = requests.delete(f"{API_URL}/api/v1/jobs/not-a-uuid", headers=HEADERS, timeout=10)
    assert r.status_code == 404, r.text


def test_a_running_instance_without_a_result_fails_after_its_deadline(node):
    hostname, node_uuid = node
    lost_job, lost = running_job(hostname, node_uuid, timeout=1)
    # inside its deadline: the job timeout is 1 s, but the command's own timeout (the Linux agent's) is 1 hour
    long_job, long = running_job(hostname, node_uuid, timeout=1,
                                 command_data={"command": "sleep 3000", "timeout": 3600})
    # a timeout that is not a number is ignored, not an error
    odd_job, odd = running_job(hostname, node_uuid, timeout=1, command_data={"script": "x", "timeout": "soon"})

    instance = wait_for(lost_job, lost, "failed")
    assert TIMEOUT_NOTE in (instance.get("error_message") or "")
    assert instance.get("completed_at")
    wait_for(odd_job, odd, "failed")
    assert instances(long_job)[long]["status"] == "running"

    # a result that still comes replaces the failed state
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{lost}/result", headers=HEADERS, timeout=10,
                      json={"success": True, "exitCode": 0, "stdout": "late"})
    assert r.status_code == 200, r.text
    assert instances(lost_job)[lost]["status"] == "success"
    cancel(long_job)


def test_a_queued_instance_goes_back_to_pending_without_another_poll(node):
    hostname, node_uuid = node
    job_id = create_job(node_uuid, timeout=1)
    instance_id = poll(hostname, job_id)
    assert instances(job_id)[instance_id]["status"] == "queued"
    wait_for(job_id, instance_id, "pending")
    cancel(job_id)
