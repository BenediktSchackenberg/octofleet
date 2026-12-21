"""Service reconcile (POST /api/v1/services/{id}/reconcile): the jobs reach the nodes' agents, and the agents'
status reports (POST /api/v1/services/{id}/nodes/{node}/status) are stored, whatever node reference they use."""
import json
import os
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API = API_URL + "/api/v1"
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}
AGENT = {"X-API-Key": API_KEY or ""}


@pytest.fixture
def assigned():
    """A Windows-like node (agent ID = hostname, upper case) assigned to a new service.
    Returns (hostname, node uuid, service id)."""
    assert API_KEY, "INVENTORY_API_KEY must be set"
    tag = uuid.uuid4().hex[:8]
    hostname = f"RECONCILE-{tag}".upper()
    r = requests.post(f"{API}/inventory/full", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname, "system": {"os": {"name": "Microsoft Windows 11 Pro"}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API}/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    node_uuid = r.json()["id"]
    r = requests.post(f"{API}/service-classes", headers=HEADERS, timeout=10, json={
        "name": f"reconcile-{tag}", "serviceType": "single", "requiredPackages": ["7zip"], "healthCheck": {}})
    assert r.status_code == 200, r.text
    r = requests.post(f"{API}/services", headers=HEADERS, timeout=10, json={"name": f"svc-{tag}", "classId": r.json()["id"]})
    assert r.status_code == 200, r.text
    service_id = r.json()["id"]
    r = requests.post(f"{API}/services/{service_id}/nodes", headers=HEADERS, timeout=10, json={"nodeId": node_uuid})
    assert r.status_code == 200, r.text
    return hostname, node_uuid, service_id


def assignment(service_id, hostname):
    r = requests.get(f"{API}/nodes/{hostname}/service-assignments", headers=AGENT, timeout=10)
    assert r.status_code == 200, r.text
    return next(s for s in r.json()["services"] if s["serviceId"] == service_id)


@pytest.mark.parametrize("poll_as", ["win-{lower}", "{host}"])
def test_reconcile_job_reaches_the_agent(assigned, poll_as):
    """The Windows agent polls as win-<host> (JobPoller); the Linux agent as its hostname."""
    hostname, node_uuid, service_id = assigned
    r = requests.post(f"{API}/services/{service_id}/reconcile", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["jobsCreated"] == 1
    job_id = r.json()["jobs"][0]["jobId"]

    r = requests.get(f"{API}/services/{service_id}", headers=HEADERS, timeout=10)
    assert r.json()["status"] == "provisioning"

    r = requests.get(f"{API}/jobs/pending/{poll_as.format(lower=hostname.lower(), host=hostname)}", headers=AGENT, timeout=10)
    assert r.status_code == 200, r.text
    jobs = [j for j in r.json()["jobs"] if j["jobId"] == job_id]
    assert len(jobs) == 1, r.text
    payload = json.loads(jobs[0]["commandPayload"])
    assert jobs[0]["commandType"] == "service_reconcile"
    assert payload["serviceDefinition"]["serviceId"] == service_id
    assert payload["serviceDefinition"]["requiredPackages"] == ["7zip"]

    # the job page names the run's node
    r = requests.get(f"{API}/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert [i["hostname"] for i in r.json()["instances"]] == [hostname]


@pytest.mark.parametrize("node_ref", ["{host}", "{lower}", "{uuid}"])
def test_status_report_by_any_node_reference(assigned, node_ref):
    hostname, node_uuid, service_id = assigned
    ref = node_ref.format(host=hostname, lower=hostname.lower(), uuid=node_uuid)
    r = requests.post(f"{API}/services/{service_id}/nodes/{ref}/status", headers=AGENT, timeout=10, json={
        "status": "active", "healthStatus": "healthy", "stateVersion": 1, "action": "reconcile", "result": "success",
        "message": "Reconciliation completed"})
    assert r.status_code == 200, r.text
    a = assignment(service_id, hostname)
    assert a["status"] == "active" and a["currentVersion"] == 1 and a["needsReconcile"] is False


@pytest.mark.parametrize("sent, stored", [
    ({"status": "failed", "healthStatus": "unhealthy", "result": "warning"}, ("provisioning", "unhealthy")),  # Linux agent
    ({"status": "active", "healthStatus": "drifted"}, ("active", "unhealthy")),  # Windows assignment poller
    ({"status": "provisioning", "healthStatus": "unhealthy", "result": "failed"}, ("provisioning", "unhealthy")),
])
def test_status_values_agents_send_are_stored(assigned, sent, stored):
    hostname, _, service_id = assigned
    r = requests.post(f"{API}/services/{service_id}/nodes/{hostname}/status", headers=AGENT, timeout=10, json=sent)
    assert r.status_code == 200, r.text
    a = assignment(service_id, hostname)
    assert a["status"] == stored[0]
    assert a["currentVersion"] is None and a["needsReconcile"] is True


def test_status_report_for_unknown_node_or_service(assigned):
    hostname, _, service_id = assigned
    body = {"status": "active", "healthStatus": "healthy"}
    r = requests.post(f"{API}/services/{service_id}/nodes/no-such-node-{uuid.uuid4().hex[:6]}/status", headers=AGENT, timeout=10, json=body)
    assert r.status_code == 404, r.text
    r = requests.post(f"{API}/services/{uuid.uuid4()}/nodes/{hostname}/status", headers=AGENT, timeout=10, json=body)
    assert r.status_code == 404, r.text
    r = requests.post(f"{API}/services/not-a-uuid/nodes/{hostname}/status", headers=AGENT, timeout=10, json=body)
    assert r.status_code == 404, r.text


def test_service_detail_sends_json_fields_as_json(assigned):
    """GET /services/{id}: the template's roles, health check and the config values are JSON, not strings
    (the service page maps the roles in its Add node dialog)."""
    _, node_uuid, service_id = assigned
    r = requests.get(f"{API}/services/{service_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["available_roles"] == ["primary"]
    assert body["health_check"] == {}
    assert body["config_values"] == {}
    assert [n["node_id"] for n in body["nodes"]] == [node_uuid]
