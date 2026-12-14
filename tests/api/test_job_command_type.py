"""POST /api/v1/jobs and the job type: powershell jobs are created, a type no agent knows or no type is a 400.
Before, the insert ran into jobs_command_type_check / NOT NULL and the request ended as a 500 without CORS
headers, so the browser only said "Failed to fetch"."""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
AGENT = {"X-API-Key": os.getenv("INVENTORY_API_KEY", ""), "Content-Type": "application/json"}
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def node():
    hostname = f"job-type-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API}/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "hardware": {"cpu": {"name": "Test CPU", "cores": 2}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API}/nodes/{hostname}", headers=ADMIN, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def post_job(node, **fields):
    body = {"name": f"job type test {uuid.uuid4().hex[:6]}", "targetType": "device", "targetId": node,
            "commandData": {"command": "Get-Date"}, **fields}
    return requests.post(f"{API}/jobs", headers=ADMIN, timeout=10, json=body)


def test_a_powershell_job_is_created(node):
    r = post_job(node, commandType="powershell")
    assert r.status_code == 200, r.text
    job = requests.get(f"{API}/jobs/{r.json()['id']}", headers=ADMIN, timeout=10)
    assert job.status_code == 200, job.text
    assert job.json()["command_type"] == "powershell"
    requests.delete(f"{API}/jobs/{r.json()['id']}", headers=ADMIN, timeout=10)


@pytest.mark.parametrize("fields", [{"commandType": "powershel"}, {}, {"commandType": None}],
                         ids=["unknown type", "no type", "null type"])
def test_a_type_no_agent_knows_is_a_bad_request(node, fields):
    r = post_job(node, **fields)
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert detail.startswith("commandType: one of ") and "powershell" in detail and "run" in detail
