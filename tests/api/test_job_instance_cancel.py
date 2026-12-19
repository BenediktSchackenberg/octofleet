"""C8-17: a patch deployment's cancel closes its open runs; a cancel per run (job_cancel).

The lab case: a deployment (a ring of cluster nodes) was cancelled and its queued/running runs stayed queued/running.
Here: a deployment with a pending, a queued, a held (cluster node without a maintenance window) and a running run ->
cancel -> pending/queued/held are cancelled and never handed out afterwards, the running one gets its cancel requested
(it stays running until the agent reports); the agent's state route says so; the agent's cancelled result keeps what
it installed. Per run: cancel, idempotent, 409 for a finished run, 403 for a viewer before any 409, audited.
"""
import json
import os
import random
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
# the admin's session only (no key): the cancel names the signed-in user
HEADERS = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}
AGENT = {"X-API-Key": API_KEY or "", "Content-Type": "application/json"}
WINDOWS = {"name": "Microsoft Windows Server 2025 Datacenter"}


def api(method, path, expect=200, headers=None, **kwargs):
    r = requests.request(method, f"{API_URL}/api/v1{path}", headers=headers or HEADERS, timeout=30, **kwargs)
    assert r.status_code == expect, f"{method} {path}: {r.status_code} {r.text}"
    return r.json() if r.content else None


def node(cluster=None):
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = f"jic-{uuid.uuid4().hex[:8]}"
    system = {"os": WINDOWS, **({"cluster": cluster} if cluster else {})}
    api("POST", "/inventory/full", headers=AGENT, json={"hostname": hostname, "nodeId": hostname, "system": system})
    return hostname, api("GET", f"/nodes/{hostname}")["id"]


def poll(hostname):
    return api("GET", f"/jobs/pending/{hostname}", headers=AGENT)["jobs"]


def start(instance_id):
    return api("POST", f"/jobs/instances/{instance_id}/start", headers=AGENT)["status"]


def runs(job_id):
    return {i["node_uuid"]: i for i in api("GET", f"/jobs/{job_id}")["instances"]}


def viewer():
    name = f"jic-viewer-{uuid.uuid4().hex[:8]}"
    password = f"Jic-{uuid.uuid4().hex[:10]}9!"
    r = requests.post(f"{API_URL}/api/v1/users", headers=HEADERS, json={"username": name, "password": password}, timeout=10)
    assert r.status_code in (200, 201), r.text
    user_id = r.json()["id"]
    assert requests.post(f"{API_URL}/api/v1/users/{user_id}/roles/viewer", headers=HEADERS, timeout=10).status_code == 200
    login = requests.post(f"{API_URL}/api/v1/auth/login", json={"username": name, "password": password}, timeout=10)
    assert login.status_code == 200, login.text
    return user_id, {"Authorization": f"Bearer {login.json()['access_token']}", "Content-Type": "application/json"}


def me():
    return api("GET", "/auth/me")["username"]


def audit(action, resource_id):
    return api("GET", "/audit", params={"action": action, "resource_id": resource_id})["entries"]


@pytest.fixture(scope="module")
def deployment():
    """Four Windows nodes: running, queued, held by the cluster gate, pending - one deployment of one approved update"""
    kb = f"KB59{random.randint(10000, 99999)}"
    running, queued, pending = node(), node(), node()
    held = node(cluster={"member": True, "state": "member", "name": f"CLU-{uuid.uuid4().hex[:6].upper()}",
                         "nodes": ["NODE-A", "NODE-B"], "s2d": True, "error": None})
    api("POST", "/patches/scan-results", headers=AGENT, json={"node_id": running[0], "scan": {"status": "succeeded"}, "patches": [
        {"kb_id": kb, "title": f"2026-12 Cumulative Update ({kb})", "severity": "critical", "category": "security"}]})
    patch_id = next(p["id"] for p in api("GET", "/patches/catalog", params={"search": kb})["items"] if p["kb_id"] == kb)
    api("PATCH", f"/patches/catalog/{patch_id}/approve")
    dep = api("POST", "/patches/deployments", json={
        "name": f"jic-{kb}", "patches": [patch_id], "reboot_policy": "no_reboot",
        "node_ids": [running[1], queued[1], held[1], pending[1]]})
    job_id = str(next(j["job_id"] for j in api("GET", "/jobs", params={"limit": 200})["jobs"]
                      if j["name"] == f"jic-{kb}"))
    # the running node fetched and started it, the queued one fetched it, the held one waits for a window
    run_jobs = poll(running[0])
    running_instance = next(j["instanceId"] for j in run_jobs if str(j["jobId"]) == job_id)
    assert start(running_instance) == "running"
    queued_instance = next(j["instanceId"] for j in poll(queued[0]) if str(j["jobId"]) == job_id)
    assert [j for j in poll(held[0]) if str(j["jobId"]) == job_id] == []
    states = runs(job_id)
    assert states[held[1]]["status"] == "pending" and states[held[1]]["waiting_reason"] == "cluster_maintenance_window"
    assert (states[queued[1]]["status"], states[pending[1]]["status"]) == ("queued", "pending")
    return {"kb": kb, "patch": patch_id, "dep": dep["id"], "job": job_id, "running": running, "queued": queued,
            "held": held, "pending": pending, "running_instance": running_instance, "queued_instance": queued_instance}


def test_a_deployments_cancel_closes_every_open_run(deployment):
    d = deployment
    body = api("POST", f"/patches/deployments/{d['dep']}/cancel", json={"reason": "wrong ring"})
    assert body["status"] == "cancelled"
    assert (body["instancesCancelled"], body["cancelRequested"]) == (3, 1)
    assert body["agentsWithoutCancel"] == 1  # the test node reports no install_cancel: it finishes the installation
    states = runs(d["job"])
    for key in ("queued", "held", "pending"):
        run = states[d[key][1]]
        assert run["status"] == "cancelled", (key, run)
        assert (run["cancel_requested_by"], run["cancel_reason"]) == (me(), "wrong ring")
        assert run["cancel_requested_at"]
    run = states[d["running"][1]]
    assert run["status"] == "running" and run["cancel_requested_at"] and run["cancel_requested_by"] == me()
    assert api("GET", f"/patches/deployments/{d['dep']}")["status"] == "cancelled"
    entries = audit("patch.deployment_cancelled", d["dep"])
    assert len(entries) == 1 and entries[0]["details"]["reason"] == "wrong ring"
    assert entries[0]["details"]["state_before"] in ("pending", "in_progress")

    # never handed out afterwards; the queued one is skipped at its start; the held one stays out at its next window
    for key in ("queued", "held", "pending", "running"):
        assert [j for j in poll(d[key][0]) if str(j["jobId"]) == d["job"]] == [], key
    assert start(d["queued_instance"]) == "cancelled"
    assert runs(d["job"])[d["held"][1]]["status"] == "cancelled"

    # the agent asks before its next update: cancel requested (the queued one: cancelled)
    state = api("GET", f"/jobs/instances/{d['running_instance']}/state", headers=AGENT)
    assert (state["status"], state["cancelRequested"]) == ("running", True)
    assert api("GET", f"/jobs/instances/{d['queued_instance']}/state", headers=AGENT)["cancelRequested"] is True
    api("GET", f"/jobs/instances/{uuid.uuid4()}/state", expect=404, headers=AGENT)

    # idempotent: a second cancel changes nothing and writes no second audit entry
    again = api("POST", f"/patches/deployments/{d['dep']}/cancel", json={})
    assert (again["status"], again["instancesCancelled"], again["cancelRequested"]) == ("cancelled", 0, 1)
    assert len(audit("patch.deployment_cancelled", d["dep"])) == 1

    # the agent stopped before the update: the run is cancelled with what it said; the result is excluded, not failed
    result = {"installed": [], "failed": [], "cancelled": True,
              "outcomes": {d["kb"]: {"outcome": "cancelled", "hint": "not installed: the job was cancelled before this update"}}}
    api("POST", f"/jobs/instances/{d['running_instance']}/result", headers=AGENT, json={
        "success": False, "cancelled": True, "exitCode": 1, "stdout": "=== MAIN COMMAND ===\n" + json.dumps(result)})
    run = runs(d["job"])[d["running"][1]]
    assert run["status"] == "cancelled" and json.loads(run["stdout"].split("\n", 1)[1])["cancelled"] is True
    results = {r["node_id"]: r["status"] for r in api("GET", f"/patches/deployments/{d['dep']}")["results"]}
    assert set(results.values()) == {"excluded"}, results
    logs = api("GET", f"/jobs/{d['job']}/instances/{d['running_instance']}/logs")["logs"]
    assert any(line["message"].startswith(f"Cancel requested by {me()} (wrong ring)") for line in logs), logs
    assert any("the agent stopped before its next Windows Update step" in line["message"] for line in logs), logs


def test_unknown_deployment_is_404_and_a_viewer_gets_403():
    api("POST", f"/patches/deployments/{uuid.uuid4()}/cancel", expect=404)
    api("POST", "/patches/deployments/not-a-uuid/cancel", expect=404)
    user_id, headers = viewer()
    try:
        api("POST", f"/patches/deployments/{uuid.uuid4()}/cancel", expect=403, headers=headers)
    finally:
        requests.delete(f"{API_URL}/api/v1/users/{user_id}", headers=HEADERS, timeout=10)


def install_job(node_uuid, kb):
    return api("POST", "/jobs", json={"name": "Install one update", "targetType": "device", "targetId": node_uuid,
                                      "commandType": "patch_install", "commandData": {"kb_ids": [kb]}})["id"]


def instance_of(job_id):
    return api("GET", f"/jobs/{job_id}")["instances"][0]["id"]


def cancel(job_id, instance_id, expect=200, headers=None, reason=None):
    return api("POST", f"/jobs/{job_id}/instances/{instance_id}/cancel", expect=expect, headers=headers,
               json={"reason": reason} if reason else {})


def test_cancel_one_run(deployment):
    hostname, node_uuid = node()
    job_id = install_job(node_uuid, deployment["kb"])
    instance_id = instance_of(job_id)
    body = cancel(job_id, instance_id, reason="not tonight")
    assert (body["status"], body["was"], body["changed"]) == ("cancelled", "pending", True)
    run = api("GET", f"/jobs/{job_id}")["instances"][0]
    assert (run["status"], run["cancel_requested_by"], run["cancel_reason"]) == ("cancelled", me(), "not tonight")
    assert [j for j in poll(hostname) if str(j["jobId"]) == job_id] == []
    entries = audit("job.instance_cancelled", instance_id)
    assert len(entries) == 1
    details = entries[0]["details"]
    assert (details["state_before"], details["state_after"], details["reason"], details["job_id"], details["node_id"]) == \
        ("pending", "cancelled", "not tonight", job_id, node_uuid)
    assert (details["hostname"], details["by"]) == (hostname, me())
    # idempotent
    again = cancel(job_id, instance_id)
    assert (again["status"], again["changed"]) == ("cancelled", False)
    assert len(audit("job.instance_cancelled", instance_id)) == 1


def test_cancel_one_running_installation_is_requested(deployment):
    hostname, node_uuid = node()
    job_id = install_job(node_uuid, deployment["kb"])
    instance_id = next(j["instanceId"] for j in poll(hostname) if str(j["jobId"]) == job_id)
    assert start(instance_id) == "running"
    body = cancel(job_id, instance_id)
    assert (body["status"], body["was"], body["changed"], body["agentStops"]) == ("cancel_requested", "running", True, False)
    assert api("GET", f"/jobs/{job_id}")["instances"][0]["status"] == "running"
    again = cancel(job_id, instance_id)
    assert (again["status"], again["changed"]) == ("cancel_requested", False)
    # a job with a running installation is never deleted by the job's cancel
    assert api("DELETE", f"/jobs/{job_id}")["status"] == "cancel_requested"
    assert api("GET", f"/jobs/{job_id}")["instances"][0]["status"] == "running"
    # an older agent finishes it: the result is stored as it is, the log says why
    api("POST", f"/jobs/instances/{instance_id}/result", headers=AGENT,
        json={"success": True, "exitCode": 0, "stdout": json.dumps({"installed": [deployment["kb"]], "failed": []})})
    assert api("GET", f"/jobs/{job_id}")["instances"][0]["status"] == "success"
    logs = api("GET", f"/jobs/{job_id}/instances/{instance_id}/logs")["logs"]
    assert any("the agent finished the run" in line["message"] for line in logs), logs
    # finished: 409 with the reason
    refused = cancel(job_id, instance_id, expect=409)
    assert "already finished (success)" in refused["detail"]


def test_a_viewer_gets_403_before_any_409_and_unknown_runs_are_404(deployment):
    hostname, node_uuid = node()
    job_id = install_job(node_uuid, deployment["kb"])
    instance_id = next(j["instanceId"] for j in poll(hostname) if str(j["jobId"]) == job_id)
    api("POST", f"/jobs/instances/{instance_id}/result", headers=AGENT, json={"success": False, "exitCode": 1, "stdout": "x"})
    user_id, headers = viewer()
    try:
        cancel(job_id, instance_id, expect=403, headers=headers)        # finished: the admin gets 409, the viewer 403
        cancel(job_id, str(uuid.uuid4()), expect=403, headers=headers)
    finally:
        requests.delete(f"{API_URL}/api/v1/users/{user_id}", headers=HEADERS, timeout=10)
    cancel(job_id, instance_id, expect=409)
    cancel(job_id, str(uuid.uuid4()), expect=404)
    cancel(str(uuid.uuid4()), instance_id, expect=404)
    cancel(job_id, "not-a-uuid", expect=404)
