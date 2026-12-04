"""Job results from agents: the Windows agent reports `success`, the Linux agent `status`."""
import os
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}


@pytest.fixture
def node():
    """A node registered like an agent; returns (hostname, node uuid)."""
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = f"job-result-test-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname,
                            "hardware": {"cpu": {"name": "Test CPU", "cores": 2}, "ram": {"totalGB": 4}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return hostname, r.json()["id"]


@pytest.mark.parametrize("result, expected", [
    ({"success": True, "exitCode": 0}, "success"),            # Windows agent
    ({"success": False, "exitCode": 1}, "failed"),
    ({"status": "success", "exitCode": 0}, "success"),        # Linux agent before it sent `success`
    ({"status": "failed", "exitCode": 1}, "failed"),
    ({"success": True, "status": "success", "exitCode": 0}, "success"),  # Linux agent now
    ({"exitCode": 0}, "failed"),                               # no verdict at all
])
def test_job_result_status(node, result, expected):
    hostname, node_uuid = node
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "job result test", "targetType": "device", "targetId": node_uuid,
        "commandType": "script", "commandData": {"script": "true"},
    })
    assert r.status_code == 200, r.text
    job_id = r.json()["id"]

    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    jobs = body.get("jobs", body) if isinstance(body, dict) else body
    job = next(j for j in jobs if str(j.get("jobId")) == job_id)

    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{job['instanceId']}/result", headers=HEADERS,
                      timeout=10, json={**result, "stdout": "test"})
    assert r.status_code == 200, r.text

    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["instances"][0]["status"] == expected


def test_job_result_counts_for_its_node_not_a_new_agent(node):
    """The Agent Monitor took the instance ID from the result path as the agent's name: every job
    result showed up as a new 'not registered' agent (Admin > Agent Monitor). The result counts for
    the node of the instance."""
    hostname, node_uuid = node
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "agent monitor test", "targetType": "device", "targetId": node_uuid,
        "commandType": "script", "commandData": {"script": "true"},
    })
    assert r.status_code == 200, r.text
    job_id = r.json()["id"]
    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{hostname}", headers=HEADERS, timeout=10)
    body = r.json()
    jobs = body.get("jobs", body) if isinstance(body, dict) else body
    instance_id = next(j for j in jobs if str(j.get("jobId")) == job_id)["instanceId"]
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/result", headers=HEADERS, timeout=10,
                      json={"success": True, "exitCode": 0, "stdout": "ok"})
    assert r.status_code == 200, r.text

    r = requests.get(f"{API_URL}/api/v1/admin/agent-activity", headers=HEADERS, timeout=10,
                     params={"action": "job-result", "limit": 1000})
    assert r.status_code == 200, r.text
    event = next(e for e in r.json()["events"] if instance_id in e["detail"])
    assert event["reported_name"] != instance_id
    assert event["node_id"] == node_uuid or event["reported_name"] in (node_uuid, hostname), event
    r = requests.get(f"{API_URL}/api/v1/admin/agent-status", headers=HEADERS, timeout=10, params={"q": instance_id})
    assert r.status_code == 200, r.text
    assert r.json()["total"] == 0, r.json()["agents"]


def test_result_for_an_unknown_instance_makes_no_agent_of_its_id():
    instance_id = str(uuid.uuid4())
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/result", headers=HEADERS, timeout=10,
                      json={"success": True, "exitCode": 0})
    assert r.status_code == 404, r.text
    r = requests.get(f"{API_URL}/api/v1/admin/agent-status", headers=HEADERS, timeout=10, params={"q": instance_id})
    assert r.status_code == 200 and r.json()["total"] == 0, r.text


def test_remediation_result_for_an_unknown_job_makes_no_agent_of_its_id():
    r = requests.post(f"{API_URL}/api/v1/remediation/jobs/987654321/result", headers=HEADERS, timeout=10,
                      json={"exitCode": 0, "output": ""})
    assert r.status_code == 404, r.text
    r = requests.get(f"{API_URL}/api/v1/admin/agent-status", headers=HEADERS, timeout=10, params={"q": "987654321"})
    assert r.status_code == 200 and r.json()["total"] == 0, r.text
