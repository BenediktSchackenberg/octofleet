"""The Linux Updates tab's "Found on": GET /inventory/linux/{node} gives each pending update the time the
node first reported that version (`first_seen_at`), like the Windows list's `discovered_at`.

The time stays while the node keeps reporting the version (later scans, other packages coming and going,
changed details); a newer version of the package is newly found; the same version under another release
key or repository keeps its time. Each test uses a distribution release of its own."""
import os
import time
import uuid
from datetime import datetime

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}


def api(method, path, expect=200, **kwargs):
    r = requests.request(method, f"{API_URL}/api/v1{path}", headers=HEADERS, timeout=30, **kwargs)
    assert r.status_code == expect, f"{method} {path}: {r.status_code} {r.text}"
    return r.json() if r.content else None


def push(hostname, release, updates):
    body = {"hostname": hostname, "nodeId": hostname, "system": {"os": {"name": "Ubuntu"}},
            "updates": {"packageManager": "apt", "totalUpdates": len(updates), "updates": updates,
                        **({"release": release} if release else {})}}
    api("POST", "/inventory/full", json=body)


def found(node_ref):
    """{name: first_seen_at} of the node's pending updates as the Updates tab reads them"""
    data = api("GET", f"/inventory/linux/{node_ref}")["data"]
    return {u["name"]: datetime.fromisoformat(u["first_seen_at"]) if u["first_seen_at"] else None
            for u in data["updates"]["updates"]}


def update(name, version, repository="ci-updates", **extra):
    return {"name": name, "newVersion": version, "arch": "amd64", "installedVersion": "1.0-1",
            "repository": repository, "security": False, **extra}


@pytest.fixture
def node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    tag = uuid.uuid4().hex[:8]
    return {"host": f"found-on-{tag}", "release": {"id": f"ci{tag}", "versionId": "1"}}


def test_first_report_sets_the_time(node):
    before = datetime.now().astimezone()
    push(node["host"], node["release"], [update("openssl", "3.5.1-1"), update("curl", "8.14.1-2")])
    times = found(node["host"])
    assert set(times) == {"openssl", "curl"}
    for value in times.values():
        assert value is not None
        assert abs((value - before).total_seconds()) < 120


def test_later_scans_keep_the_time(node):
    push(node["host"], node["release"], [update("openssl", "3.5.1-1")])
    first = found(node["host"])["openssl"]
    time.sleep(1.1)
    # another package comes, details of the kept one change (installed version, suites, phased): a rewrite of the list
    push(node["host"], node["release"], [update("openssl", "3.5.1-1", "ci-security,ci-updates", installedVersion="3.5.0-9",
                                                phased=True), update("zlib1g", "1.3.1-2")])
    times = found(node["host"])
    assert times["openssl"] == first
    assert times["zlib1g"] is not None and times["zlib1g"] > first
    # the same list again (unchanged hash) and one without the other package
    push(node["host"], node["release"], [update("openssl", "3.5.1-1")])
    assert found(node["host"])["openssl"] == first


def test_a_newer_version_is_newly_found(node):
    push(node["host"], node["release"], [update("openssl", "3.5.1-1")])
    first = found(node["host"])["openssl"]
    time.sleep(1.1)
    push(node["host"], node["release"], [update("openssl", "3.5.1-2")])
    assert found(node["host"])["openssl"] > first


def test_same_version_under_another_release_or_repository_keeps_the_time(node):
    push(node["host"], node["release"], [update("openssl", "3.5.1-1")])
    first = found(node["host"])["openssl"]
    time.sleep(1.1)
    # a point release: every version gets a row of its own under the new release key
    push(node["host"], {**node["release"], "versionId": "2"}, [update("openssl", "3.5.1-1")])
    assert found(node["host"])["openssl"] == first
    # another repository key (pacman/dnf report one repository: a move between them)
    push(node["host"], {**node["release"], "versionId": "2"}, [update("openssl", "3.5.1-1", "ci-other")])
    assert found(node["host"])["openssl"] == first


def test_installed_and_offered_again_is_newly_found(node):
    push(node["host"], node["release"], [update("openssl", "3.5.1-1")])
    first = found(node["host"])["openssl"]
    time.sleep(1.1)
    push(node["host"], node["release"], [])
    push(node["host"], node["release"], [update("openssl", "3.5.1-1")])
    assert found(node["host"])["openssl"] > first


def test_no_release_no_time(node):
    """An agent without a release (older agents) is not stored per version: no first-seen time"""
    push(node["host"], None, [update("openssl", "3.5.1-1")])
    assert found(node["host"]) == {"openssl": None}


def test_node_by_uuid_agent_id_and_hostname():
    """The route resolves the node like every node route (node_ref): UUID, agent ID or hostname"""
    assert API_KEY, "INVENTORY_API_KEY must be set"
    tag = uuid.uuid4().hex[:8]
    host, agent = f"found-on-host-{tag}", f"found-on-agent-{tag}"
    body = {"hostname": host, "nodeId": agent, "system": {"os": {"name": "Ubuntu"}},
            "updates": {"packageManager": "apt", "totalUpdates": 1, "updates": [update("openssl", "3.5.1-1")],
                        "release": {"id": f"ci{tag}", "versionId": "1"}}}
    api("POST", "/inventory/full", json=body)
    node_uuid = api("GET", f"/nodes/{agent}")["id"]
    times = {ref: found(ref)["openssl"] for ref in (node_uuid, agent, host)}
    assert len(set(times.values())) == 1 and None not in times.values()
    api("GET", f"/inventory/linux/no-such-node-{tag}", expect=404)
