"""An installation from the Patch Explorer from its creation to its end, over the routes a person and an agent use: its results
follow the agent's answer and the deployment ends as completed. Before, it stayed "pending" for ever: its jobs name their
updates by KB number, and only jobs with catalog IDs wrote the results."""
import json
import os
import random
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
USER = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}
AGENT = {"X-API-Key": API_KEY or "", "Content-Type": "application/json"}


def api(method, path, headers=USER, **kwargs):
    r = requests.request(method, f"{API_URL}/api/v1{path}", headers=headers, timeout=30, **kwargs)
    assert r.status_code == 200, f"{method} {path}: {r.status_code} {r.text}"
    return r.json() if r.content else None


@pytest.fixture
def node():
    """A Windows node with two approved updates: (hostname, node ID, KB numbers)"""
    host = f"explorer-{uuid.uuid4().hex[:8]}"
    kbs = [f"KB56{n}" for n in random.sample(range(10000, 99999), 2)]
    api("POST", "/inventory/full", json={"hostname": host, "nodeId": host, "system": {"os": {"name": "Microsoft Windows Server 2025 Standard"}}})
    api("POST", "/patches/scan-results", json={"node_id": host, "scan": {"status": "succeeded"}, "patches": [
        {"kb_id": kb, "title": f"Example update ({kb})", "severity": "critical", "category": "security"} for kb in kbs]})
    for kb in kbs:
        entry = next(p for p in api("GET", "/patches/catalog", params={"search": kb})["items"] if p["kb_id"] == kb)
        api("PATCH", f"/patches/catalog/{entry['id']}/approve")
    return host, api("GET", f"/nodes/{host}")["id"], kbs


def deploy(node_id, name):
    software = api("GET", f"/patches/explorer/node/{node_id}/software")["software"]
    updates = [{"node_id": node_id, "update_id": s["id"]} for s in software if s.get("kb_id")]
    return api("POST", "/patches/explorer/deploy", json={"updates": updates, "name": name})["deployment_id"]


def agent_installs(host, outcomes):
    """The agent fetches its job, starts it and sends what happened with each update"""
    jobs = [j for j in api("GET", f"/jobs/pending/{host}", AGENT)["jobs"] if j["commandType"] == "patch_install"]
    assert len(jobs) == 1, jobs
    assert sorted(json.loads(jobs[0]["commandPayload"])["kb_ids"]) == sorted(outcomes)
    instance = jobs[0]["instanceId"]
    api("POST", f"/jobs/instances/{instance}/start", AGENT)
    result = {"installed": [k for k, o in outcomes.items() if o == "installed"], "failed": [k for k, o in outcomes.items() if o == "failed"],
              "reboot_required": False, "outcomes": {k: {"outcome": o} for k, o in outcomes.items()}}
    api("POST", f"/jobs/instances/{instance}/result", AGENT, json={
        "success": "failed" not in outcomes.values(), "exitCode": 1 if "failed" in outcomes.values() else 0,
        "stdout": "=== MAIN COMMAND ===\n" + json.dumps(result), "durationMs": 1000})


@pytest.mark.parametrize("outcomes, explorer, counts", [
    (("installed", "installed"), "completed", {"total": 2, "completed": 2, "failed": 0, "pending": 0, "excluded": 0}),
    (("installed", "replaced"), "completed", {"total": 2, "completed": 1, "failed": 0, "pending": 0, "excluded": 1}),
    (("installed", "failed"), "failed", {"total": 2, "completed": 1, "failed": 1, "pending": 0, "excluded": 0}),
])
def test_a_deployment_ends_with_the_agents_answer(node, outcomes, explorer, counts):
    host, node_id, kbs = node
    name = f"Explorer {host}"
    deployment = deploy(node_id, name)
    path = f"/patches/explorer/deployment-status/{deployment}"
    assert api("GET", path)["status"] == "pending"
    agent_installs(host, dict(zip(kbs, outcomes)))

    status = api("GET", path)
    assert (status["status"], status["progress"]) == (explorer, counts)
    assert api("GET", f"/patches/deployments/{deployment}")["status"] == "completed"
    history = next(d for d in api("GET", "/patches/explorer/deployment-history")["deployments"] if d["id"] == deployment)
    assert history["status"] == ("partial" if explorer == "failed" else "completed")
    # the live progress says it too, and ends
    with requests.get(f"{API_URL}/api/v1/patches/explorer/deploy-stream/{deployment}", headers=USER, stream=True, timeout=10) as stream:
        assert "event: done" in stream.text
