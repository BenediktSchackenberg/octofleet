"""Every node route answers the same for a node's UUID as for its agent ID.

Pages link nodes by UUID (a hostname or agent ID can change with a rename), while agents and older
links use the agent ID. The node is registered with an agent ID that is not its hostname, as on real
fleets, so a route that only matches one of them shows up here. The routes come from the OpenAPI
schema, so a new node route is checked without touching this test.
"""
import os
import re
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}

# One path parameter that names a node.
NODE_PARAM = re.compile(r"^\{(node_id|node|node_ref|nodeId|node_uuid)\}$")
# Streams never end, and agent-only routes take the agent ID by design (the agent knows nothing else).
SKIP = re.compile(r"/(stream|ws|live-data|screen|shell)(/|$)|^/api/v1/live/|/pending/|/jobs/poll|/agent/")
# Fields that differ between two calls a moment apart.
VOLATILE = {"generated_at", "exportedAt", "now", "server_time", "refreshed_at", "checked_at", "age_seconds"}


def node_routes():
    spec = requests.get(f"{API_URL}/openapi.json", timeout=30).json()
    routes = []
    for path, methods in spec["paths"].items():
        if "get" not in methods or SKIP.search(path):
            continue
        params = re.findall(r"\{[^}]+\}", path)
        if len(params) == 1 and NODE_PARAM.match(params[0]):
            routes.append(path.replace(params[0], "{ref}"))
    return sorted(routes)


# Keys under which many routes echo the reference they were asked for.
ECHO = ("nodeId", "node_id")


def stable(value):
    """The answer without fields that change by the second."""
    if isinstance(value, dict):
        return {k: stable(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [stable(v) for v in value]
    return value


def comparable(a, ref_a, b, ref_b):
    """Both answers without a top-level echo of the reference (it differs by design)."""
    if isinstance(a, dict) and isinstance(b, dict):
        a, b = dict(a), dict(b)
        for key in ECHO:
            if a.get(key) == ref_a or b.get(key) == ref_b:
                a.pop(key, None)
                b.pop(key, None)
    return stable(a), stable(b)


@pytest.fixture(scope="module")
def registered():
    """(uuid, agent ID, hostname) of a node whose agent ID is not its hostname."""
    assert API_KEY, "INVENTORY_API_KEY must be set"
    suffix = uuid.uuid4().hex[:8]
    agent_id, hostname = f"refs-agent-{suffix}", f"refs-host-{suffix}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": agent_id,
                            "hardware": {"cpu": {"name": "Test CPU", "cores": 2}, "ram": {"totalGB": 4}},
                            "software": {"installedPrograms": [{"name": "Test App", "version": "1.0"}]}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{agent_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["hostname"] == hostname
    node_uuid = r.json()["id"]
    # Data the agent reports under its agent ID: a route that matches only one reference answers
    # differently by UUID (an empty node hid that - the Events tab showed 0 events)
    r = requests.post(f"{API_URL}/api/v1/nodes/{agent_id}/eventlog", headers=HEADERS, timeout=10, json={"events": [
        {"logName": "System", "eventId": 7036, "level": 4, "levelName": "Information", "source": "refs",
         "message": "refs test event", "recordId": 1}]})
    assert r.status_code == 200 and r.json()["inserted"] == 1, r.text
    r = requests.post(f"{API_URL}/api/v1/agents/{agent_id}/health", headers=HEADERS, timeout=10,
                      json={"queueDepth": 0, "droppedEvents": 0})
    assert r.status_code == 200, r.text
    r = requests.post(f"{API_URL}/api/v1/agents/{agent_id}/capabilities", headers=HEADERS, timeout=10,
                      json={"sensors": {"eventlog": True}, "agent_version": "0.0.0-refs", "os_type": "windows"})
    assert r.status_code == 200, r.text
    return node_uuid, agent_id, hostname


def test_the_schema_has_node_routes():
    assert len(node_routes()) >= 20, node_routes()


@pytest.mark.parametrize("route", node_routes())
def test_uuid_and_agent_id_answer_the_same(registered, route):
    node_uuid, agent_id, _ = registered
    by_uuid = requests.get(API_URL + route.format(ref=node_uuid), headers=HEADERS, timeout=30)
    by_agent = requests.get(API_URL + route.format(ref=agent_id), headers=HEADERS, timeout=30)
    assert by_uuid.status_code != 404 or by_agent.status_code == 404, f"{route}: 404 by UUID, {by_agent.status_code} by agent ID"
    assert by_uuid.status_code == by_agent.status_code, f"{route}: {by_uuid.status_code} by UUID, {by_agent.status_code} by agent ID"
    if by_uuid.ok and "json" in by_uuid.headers.get("content-type", ""):
        a, b = comparable(by_uuid.json(), node_uuid, by_agent.json(), agent_id)
        assert a == b, f"{route}: different answers by UUID and agent ID"


# Filters that pages build from the node page's URL (the node's UUID since it redirects there).
FILTERS = ["/api/v1/jobs?node={ref}", "/api/v1/jobs?node={ref}&status=failed&since_hours=168",
           "/api/v1/patches/catalog?node={ref}", "/api/v1/vulnerabilities/scans?node={ref}"]


@pytest.mark.parametrize("route", FILTERS)
def test_node_filters_by_uuid_and_agent_id(registered, route):
    node_uuid, agent_id, _ = registered
    by_uuid = requests.get(API_URL + route.format(ref=node_uuid), headers=HEADERS, timeout=30)
    by_agent = requests.get(API_URL + route.format(ref=agent_id), headers=HEADERS, timeout=30)
    assert by_uuid.status_code == by_agent.status_code == 200, f"{route}: {by_uuid.status_code} / {by_agent.status_code}"
    a, b = comparable(by_uuid.json(), node_uuid, by_agent.json(), agent_id)
    assert a == b, f"{route}: different answers by UUID and agent ID"


def test_search_names_the_uuid(registered):
    """The command palette opens a hit by its UUID."""
    node_uuid, _, hostname = registered
    r = requests.get(f"{API_URL}/api/v1/nodes/search", params={"q": hostname}, headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert [n["id"] for n in r.json()["nodes"] if n["hostname"] == hostname] == [node_uuid]
    r = requests.get(f"{API_URL}/api/v1/nodes/search", params={"q": hostname, "limit": 1000}, headers=HEADERS, timeout=10)
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("by", ["agent_id", "hostname"])
def test_a_job_for_an_agent_id_or_hostname_targets_the_node_uuid(registered, by):
    """Scripts and older callers target a node by agent ID or hostname (500 before): the job is
    stored for the node's UUID and its run links there."""
    node_uuid, agent_id, hostname = registered
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "refs test", "targetType": "device", "targetId": agent_id if by == "agent_id" else hostname,
        "commandType": "script", "commandData": {"script": "echo refs"}})
    assert r.status_code == 200, r.text
    job_id = r.json()["id"]
    try:
        job = requests.get(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, timeout=10).json()
        assert job["target_id"] == node_uuid
        assert [i["node_uuid"] for i in job["instances"]] == [node_uuid]
    finally:
        requests.delete(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, timeout=10)


@pytest.mark.parametrize("target, status", [({"targetType": "device", "targetId": "no-such-node-refs"}, 404),
                                            ({"targetType": "group", "targetId": "not-a-uuid"}, 400)])
def test_a_job_for_an_unknown_target_is_refused(target, status):
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10,
                      json={"name": "refs test", "commandType": "script", "commandData": {"script": "echo"}, **target})
    assert r.status_code == status, r.text


def test_the_node_page_finds_a_node_by_hostname(registered):
    """Links built from the hostname (v0.9.0's vulnerability links, bookmarks) open the node page,
    which then moves to the UUID - so the node itself must resolve by hostname."""
    node_uuid, agent_id, hostname = registered
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert (r.json()["id"], r.json()["node_id"]) == (node_uuid, agent_id)


def test_the_events_tab_finds_the_events_by_uuid(registered):
    """The node page asks by UUID; the agent stored its events under its agent ID (0 events before)."""
    node_uuid, agent_id, hostname = registered
    for ref in (node_uuid, agent_id, hostname):
        r = requests.get(f"{API_URL}/api/v1/nodes/{ref}/eventlog", headers=HEADERS, timeout=10)
        assert r.status_code == 200, r.text
        assert [e["message"] for e in r.json()["events"]] == ["refs test event"], ref
    for route in ("/api/v1/agents/{ref}/health/history", "/api/v1/agents/{ref}/capabilities"):
        r = requests.get(API_URL + route.format(ref=node_uuid), headers=HEADERS, timeout=10)
        assert r.status_code == 200, f"{route}: {r.status_code} {r.text}"
    r = requests.get(f"{API_URL}/api/v1/nodes/no-such-node-refs/eventlog", headers=HEADERS, timeout=10)
    assert r.status_code == 404, r.text
