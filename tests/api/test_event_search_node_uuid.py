"""The Events search by a node's UUID: the node page's Events tab asks by UUID (links go by ID),
while the events are stored under the agent ID. The node's agent ID is not its hostname, as on
real fleets, so a search that matches only one name shows up here."""
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


@pytest.fixture(scope="module")
def node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    suffix = uuid.uuid4().hex[:8]
    agent_id, hostname = f"evuuid-agent-{suffix}", f"evuuid-host-{suffix}"
    r = requests.post(f"{API_URL}/api/v1/inventory/system", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": agent_id, "os": {"name": "Microsoft Windows 11 Pro"}})
    assert r.status_code == 200, r.text
    node_uuid = requests.get(f"{API_URL}/api/v1/nodes/{agent_id}", headers=HEADERS, timeout=10).json()["id"]
    ts = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    r = requests.post(f"{API_URL}/api/v1/nodes/{agent_id}/eventlog", headers=HEADERS, timeout=10, json={"events": [
        {"logName": "System", "eventId": 7031, "level": 2, "levelName": "Error", "source": "Service Control Manager",
         "message": f"evuuid {suffix} service stopped", "timestamp": ts, "recordId": 1}]})
    assert r.status_code == 200 and r.json()["inserted"] == 1, r.text
    return node_uuid, agent_id, hostname, suffix


def search(ref):
    r = requests.get(f"{API_URL}/api/v1/events/search", headers=HEADERS, timeout=30,
                     params={"node": ref, "source": "eventlog"})
    assert r.status_code == 200, r.text
    return r.json()["events"]


def test_the_node_tab_finds_the_events_by_uuid(node):
    node_uuid, agent_id, hostname, suffix = node
    by_uuid, by_agent, by_host = search(node_uuid), search(agent_id), search(hostname)
    assert [e["eventId"] for e in by_uuid] == [7031], by_uuid
    assert by_uuid == by_agent == by_host
    assert by_uuid[0]["nodeUuid"] == node_uuid and by_uuid[0]["hostname"] == hostname


def test_an_unknown_uuid_finds_nothing(node):
    assert search(str(uuid.uuid4())) == []


def test_the_export_takes_the_uuid(node):
    node_uuid, _, _, suffix = node
    r = requests.get(f"{API_URL}/api/v1/events/export", headers=HEADERS, timeout=30,
                     params={"node": node_uuid, "source": "eventlog", "format": "csv"})
    assert r.status_code == 200, r.text
    assert f"evuuid {suffix} service stopped" in r.text
