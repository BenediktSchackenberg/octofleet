"""Shell and screen sessions: started from a page by the node's UUID or hostname, kept under the
agent ID the agent polls by, and written to the audit log."""
import os
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def registered():
    """(uuid, agent ID, hostname) of a node whose agent ID is not its hostname."""
    assert API_KEY, "INVENTORY_API_KEY must be set"
    suffix = uuid.uuid4().hex[:8]
    agent_id, hostname = f"sessions-agent-{suffix}", f"sessions-host-{suffix}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": agent_id,
                            "hardware": {"cpu": {"name": "Test CPU", "cores": 2}, "ram": {"totalGB": 4}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{agent_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["id"], agent_id, hostname


def audit_entries(resource_type, session_id):
    r = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, timeout=10,
                     params={"resource_type": resource_type, "resource_id": session_id})
    assert r.status_code == 200, r.text
    body = r.json()
    return body.get("entries", body.get("items", body)) if isinstance(body, dict) else body


@pytest.mark.parametrize("by", ["uuid", "hostname", "agent_id"])
def test_shell_session_goes_to_the_agent_id_and_is_audited(registered, by):
    node_uuid, agent_id, hostname = registered
    ref = {"uuid": node_uuid, "hostname": hostname, "agent_id": agent_id}[by]
    r = requests.post(f"{API_URL}/api/v1/shell/start/{ref}?shell_type=bash", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    session = r.json()
    try:
        assert session["node_id"] == agent_id.upper()
        entries = audit_entries("shell_session", session["session_id"])
        assert len(entries) == 1, entries
        assert entries[0]["action"] == "shell_session_start"
    finally:
        requests.post(f"{API_URL}/api/v1/shell/stop/{session['session_id']}", headers=HEADERS, timeout=10)


def test_screen_session_by_uuid_goes_to_the_agent_id_and_is_audited(registered):
    node_uuid, agent_id, _ = registered
    r = requests.post(f"{API_URL}/api/v1/screen/start/{node_uuid}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    session = r.json()
    try:
        assert session["node_id"] == agent_id.upper()
        entries = audit_entries("screen_session", session["session_id"])
        assert len(entries) == 1, entries
        assert entries[0]["action"] == "screen_session_start"
    finally:
        requests.delete(f"{API_URL}/api/v1/screen/session/{session['session_id']}", headers=HEADERS, timeout=10)


@pytest.mark.parametrize("kind", ["shell", "screen"])
def test_unknown_node_is_404(kind):
    r = requests.post(f"{API_URL}/api/v1/{kind}/start/no-such-node-{uuid.uuid4().hex[:8]}", headers=HEADERS, timeout=10)
    assert r.status_code == 404, r.text
