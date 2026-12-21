"""Octofleet never restarts a failover cluster node (cluster_guard): the inventory's cluster fields, the reboot request
skips the node with reason cluster_node (no job), a reboot job is not handed out, an installation's reboot choice
becomes no reboot with a note in the job, the agent's blocked_cluster report, older agents (ClusSvc in the services)."""
import json
import os
import random
import uuid

import pytest
import requests
from test_cluster_maintenance_window import allow_outside_runs, healthy_inventory

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
TOKEN = os.getenv("TEST_ADMIN_TOKEN", "")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
AGENT = {"X-API-Key": API_KEY or "", "Content-Type": "application/json"}

S2D = {"member": True, "state": "member", "name": "CLU-S2D", "nodes": ["NODE-A", "NODE-B", "NODE-C"], "s2d": True,
       "error": None}
NONE = {"member": False, "state": "none", "name": None, "nodes": [], "s2d": None, "error": None}
CLUSSVC = {"total": 1, "running": 1, "services": [{"name": "ClusSvc", "displayName": "Cluster Service",
                                                   "state": "Running", "startMode": "Auto"}]}
WINDOWS = {"name": "Microsoft Windows Server 2025 Datacenter"}


def push(hostname, system):
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "system": system})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def node(system):
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = f"clu-{uuid.uuid4().hex[:8]}"
    return hostname, push(hostname, system)


def status(node_uuid):
    r = requests.get(f"{API_URL}/api/v1/nodes/{node_uuid}/reboot", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def reboot(ids, **extra):
    r = requests.post(f"{API_URL}/api/v1/nodes/reboot", headers=HEADERS, timeout=30,
                      json={"node_ids": ids, "when": "now", **extra})
    assert r.status_code == 200, r.text
    return r.json()


def pending(hostname):
    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{hostname}", headers=AGENT, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["jobs"]


def create_job(node_uuid, command_type, data):
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": f"cluster guard {command_type}", "targetType": "device", "targetId": node_uuid,
        "commandType": command_type, "commandData": data})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def instances(job_id):
    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["instances"]


def approved_kb(hostname):
    """A KB the node reported and the catalog approves (an installation job needs one)"""
    kb = f"KB58{random.randint(10000, 99999)}"
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=AGENT, timeout=10, json={
        "node_id": hostname, "scan": {"status": "succeeded", "source": "wsus"},
        "patches": [{"kb_id": kb, "title": f"2026-12 Cumulative Update ({kb})", "category": "security",
                     "severity": "Critical", "update_id": str(uuid.uuid4())}]})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/patches/catalog", headers=HEADERS, params={"search": kb}, timeout=10)
    entry = next(p for p in r.json()["items"] if p["kb_id"] == kb)
    assert requests.patch(f"{API_URL}/api/v1/patches/catalog/{entry['id']}/approve", headers=HEADERS, timeout=10).status_code == 200
    return kb


def run_logs(job_id, instance_id):
    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}/instances/{instance_id}/logs", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    return body.get("logs", body) if isinstance(body, dict) else body


def test_cluster_node_is_never_rebooted():
    hostname, node_uuid = node({"os": WINDOWS, "services": CLUSSVC, "cluster": S2D})
    cluster = status(node_uuid)["cluster"]
    assert cluster["state"] == "member" and cluster["name"] == "CLU-S2D" and cluster["s2d"] is True
    assert cluster["nodes"] == ["NODE-A", "NODE-B", "NODE-C"]
    system = requests.get(f"{API_URL}/api/v1/inventory/system/{node_uuid}", headers=HEADERS, timeout=10).json()["data"]
    assert system["cluster"]["name"] == "CLU-S2D"
    # the dialog's preview names the reason
    r = requests.post(f"{API_URL}/api/v1/nodes/reboot/preview", headers=HEADERS, json={"node_ids": [node_uuid]}, timeout=30)
    assert r.status_code == 200, r.text
    row = r.json()["nodes"][0]
    assert row["blocker"] == "cluster_node" and row["cluster"]["name"] == "CLU-S2D"
    # the request: skipped, never a job
    answer = reboot([node_uuid])
    assert answer["jobs"] == [] and answer["skipped"] == [{"node": node_uuid, "reason": "cluster_node"}]
    assert not [j for j in pending(hostname) if j["commandType"] == "reboot"]


def test_unknown_state_is_refused_too():
    _, node_uuid = node({"os": WINDOWS, "cluster": {"member": True, "state": "unknown", "nodes": [],
                                                    "error": "cluster service enabled, cluster not readable: Access denied"}})
    assert status(node_uuid)["cluster"]["state"] == "unknown"
    assert reboot([node_uuid])["skipped"][0]["reason"] == "cluster_node"


def test_old_agent_without_the_field():
    # no cluster field and no cluster service: an ordinary node, the reboot goes out
    _, plain = node({"os": WINDOWS, "services": {"services": [{"name": "Spooler", "state": "Running"}]}})
    assert status(plain)["cluster"] is None
    assert len(reboot([plain])["jobs"]) == 1
    # ClusSvc running in the services: unknown -> refused
    _, clustered = node({"os": WINDOWS, "services": CLUSSVC})
    cluster = status(clustered)["cluster"]
    assert cluster["state"] == "unknown" and cluster["source"] == "services"
    assert reboot([clustered])["skipped"][0]["reason"] == "cluster_node"


def test_a_partial_report_keeps_the_guard_and_a_new_report_ends_it():
    hostname, node_uuid = node({"os": WINDOWS, "cluster": S2D})
    # os only (no services, no cluster): what was stored stays
    push(hostname, {"os": WINDOWS})
    assert status(node_uuid)["cluster"]["name"] == "CLU-S2D"
    # the node left the cluster (evicted): the agent says none
    push(hostname, {"os": WINDOWS, "services": {"services": []}, "cluster": NONE})
    assert status(node_uuid)["cluster"] is None


def test_reboot_job_is_not_handed_out():
    hostname, node_uuid = node({"os": WINDOWS, "cluster": S2D})
    job_id = create_job(node_uuid, "reboot", {"action": "reboot"})
    assert not [j for j in pending(hostname) if str(j["jobId"]) == job_id]
    run = instances(job_id)[0]
    assert run["status"] == "failed"
    assert "failover cluster node" in (run.get("error_message") or run.get("errorMessage") or "")
    # a cancel still goes out (it only withdraws)
    cancel_id = create_job(node_uuid, "reboot", {"action": "cancel"})
    assert [j for j in pending(hostname) if str(j["jobId"]) == cancel_id]


def open_window(node_uuid):
    """Installs on a cluster node go out only in one of its maintenance windows (cluster_window): every day, all day"""
    r = requests.post(f"{API_URL}/api/v1/maintenance-windows", headers=HEADERS, timeout=10, json={
        "name": f"guard-{uuid.uuid4().hex[:6]}", "startTime": "00:00", "endTime": "23:59:59",
        "daysOfWeek": [1, 2, 3, 4, 5, 6, 7], "timezone": "UTC", "targetType": "node", "targetId": node_uuid})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_installation_on_a_cluster_node_does_not_restart():
    # a cluster of its own, named once per test run: one node of a cluster installs at a time, and this test leaves its
    # install handed out (queued) - with a fixed name, a second run on the same database waited for the first run's node
    # ("cluster_busy") and found no job
    cluster_name = f"CLU-S2D-GUARD-{uuid.uuid4().hex[:6].upper()}"
    # C8-14: a healthy cluster (its inventory read): the gate holds every install of a cluster whose state is not known
    hostname, node_uuid = node({"os": WINDOWS, "cluster": {**S2D, "name": cluster_name, "inventory": healthy_inventory(cluster_name)}})
    allow_outside_runs(cluster_name)   # C8-11: this test is about the restart, not "installs only through runs"
    window = open_window(node_uuid)
    try:
        job_id = create_job(node_uuid, "patch_install", {"kb_ids": [approved_kb(hostname)], "reboot_policy": "force"})
        job = next(j for j in pending(hostname) if str(j["jobId"]) == job_id)
    finally:
        requests.delete(f"{API_URL}/api/v1/maintenance-windows/{window}", headers=HEADERS, timeout=10)
    payload = json.loads(job["commandPayload"])
    assert payload["reboot_policy"] == "no_reboot" and payload["reboot_blocked"] == "cluster_node"
    # no restart policy for the toast: nothing will restart
    assert "notifications" not in payload
    notes = [entry["message"] for entry in run_logs(job_id, job["instanceId"])]
    assert any("Octofleet does not restart cluster nodes" in n and f"({cluster_name})" in n for n in notes), notes
    # an ordinary node keeps its reboot choice
    plain_host, plain = node({"os": WINDOWS})
    plain_job = create_job(plain, "patch_install", {"kb_ids": [approved_kb(plain_host)], "reboot_policy": "force"})
    plain_payload = json.loads(next(j for j in pending(plain_host) if str(j["jobId"]) == plain_job)["commandPayload"])
    assert plain_payload["reboot_policy"] == "force" and "reboot_blocked" not in plain_payload


def test_blocked_cluster_report_from_the_agent():
    hostname, node_uuid = node({"os": WINDOWS})
    assert status(node_uuid)["cluster"] is None
    refusal = ("Restart refused: this machine is a node of failover cluster CLU-S2D (S2D: yes); "
               "Octofleet does not restart cluster nodes")
    r = requests.post(f"{API_URL}/api/v1/agent/restart/{hostname}", headers=AGENT, timeout=10,
                      json={"state": "blocked_cluster", "reason": refusal, "job_id": None})
    assert r.status_code == 200, r.text
    cluster = status(node_uuid)["cluster"]
    assert cluster["state"] == "unknown" and cluster["source"] == "restart_report" and "CLU-S2D" in cluster["error"]
    assert reboot([node_uuid])["skipped"][0]["reason"] == "cluster_node"
    # an error field is only for state failed
    r = requests.post(f"{API_URL}/api/v1/agent/restart/{hostname}", headers=AGENT, timeout=10,
                      json={"state": "blocked_cluster", "error": "x"})
    assert r.status_code == 400


def test_fleet_row_shows_the_reason():
    hostname, node_uuid = node({"os": WINDOWS, "cluster": S2D})
    r = requests.get(f"{API_URL}/api/v1/patches/fleet", headers=HEADERS, params={"q": hostname, "limit": 10}, timeout=30)
    assert r.status_code == 200, r.text
    row = next(n for n in r.json()["nodes"] if n["id"] == node_uuid)
    assert row["cluster"]["name"] == "CLU-S2D"
