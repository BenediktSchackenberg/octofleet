"""A node's deployment report reaches the deployment's page: the Windows agent posts exit_code / error_message
(snake_case); the server read only exitCode / errorMessage, so a failed deployment showed no reason."""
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
def deployment():
    """A node, a package version and a deployment to that node; returns (hostname, deployment id)."""
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = f"deploy-status-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "hardware": {"cpu": {"name": "Test CPU"}}})
    assert r.status_code == 200, r.text
    node_id = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10).json()["id"]
    r = requests.post(f"{API_URL}/api/v1/packages", headers=HEADERS, timeout=10,
                      json={"name": f"deploy-status-{uuid.uuid4().hex[:8]}", "vendor": "Test"})
    assert r.status_code == 200, r.text
    package_id = r.json()["id"]
    r = requests.post(f"{API_URL}/api/v1/packages/{package_id}/versions", headers=HEADERS, timeout=10,
                      json={"version": "1.0", "filename": "setup.msi", "installCommand": "msi", "sha256Hash": "0" * 64,
                            "downloadUrl": "https://example.org/setup.msi"})
    assert r.status_code == 200, r.text
    r = requests.post(f"{API_URL}/api/v1/deployments", headers=HEADERS, timeout=10,
                      json={"name": "status report", "packageVersionId": r.json()["id"], "targetType": "node",
                            "targetId": node_id})
    assert r.status_code == 200, r.text
    return hostname, r.json()["id"]


def node_row(deployment_id):
    r = requests.get(f"{API_URL}/api/v1/deployments/{deployment_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    [row] = r.json()["nodes"]
    return row


def report(hostname, deployment_id, body):
    r = requests.post(f"{API_URL}/api/v1/nodes/{hostname}/deployments/{deployment_id}/status", headers=AGENT,
                      timeout=10, json=body)
    assert r.status_code == 200, r.text


def test_the_windows_agents_failure_report_keeps_exit_code_and_error(deployment):
    hostname, deployment_id = deployment
    report(hostname, deployment_id, {"status": "downloading", "exit_code": None, "error_message": None})
    report(hostname, deployment_id, {"status": "failed", "exit_code": -1,
                                     "error_message": "Hash mismatch: expected 000, got abc"})
    row = node_row(deployment_id)
    assert (row["status"], row["exit_code"], row["error_message"]) == \
        ("failed", -1, "Hash mismatch: expected 000, got abc")


def test_camel_case_reports_still_work(deployment):
    hostname, deployment_id = deployment
    report(hostname, deployment_id, {"status": "success", "exitCode": 3010})
    row = node_row(deployment_id)
    assert (row["status"], row["exit_code"], row["error_message"]) == ("success", 3010, None)


def test_an_unsigned_windows_exit_code_is_stored(deployment):
    hostname, deployment_id = deployment
    report(hostname, deployment_id, {"status": "failed", "exit_code": 0x80070643, "error_message": "msiexec"})
    assert node_row(deployment_id)["exit_code"] == 0x80070643 - 2**32
