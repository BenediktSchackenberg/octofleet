"""Cluster runs, confirmed mode (cluster_run_steps.py): one node at a time, one step at a time; before every changing
step a fresh check (a pretend of that step) and a click; a check that fails stops the run and leaves the node as it is
with the manual commands; a failed step stops it the same way; the kill switches (per cluster, global) stop between
steps and refuse a start; no start outside a maintenance window; installs of the cluster held during a run except the
node at its install step; retries and max failed nodes; the restart must be followed by a boot; permissions (403 before
any 409); stale clicks refused; every click audited. The agents are simulated through the agent API (invented names)."""
import datetime
import json
import os
import time
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
TOKEN = os.getenv("TEST_ADMIN_TOKEN", "")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
AGENT = {"X-API-Key": API_KEY or "", "Content-Type": "application/json"}
WINDOWS = {"name": "Microsoft Windows Server 2025 Datacenter"}
BOOTED_LONG_AGO = "2026-01-01T00:00:00Z"


def local():
    """The node's own values (cluster.local): read now, plenty of free memory, no VM - the capacity check passes"""
    return {"readAt": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"), "totalMb": 256 * 1024,
            "freeMb": 128 * 1024, "vms": [], "policy": {"locked": False, "reason": "full language mode"}}


def push(hostname, cid, name, parts, run_version=3):
    cluster = {"member": True, "state": "member", "name": name, "nodes": [], "s2d": False, "error": None, "runVersion": run_version,
               "inventory": {"id": cid, "idSource": "wmi", "name": name, "s2d": False, "readAt": "2026-12-17T09:00:00Z", "parts": parts},
               "local": local()}
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "system": {"os": WINDOWS, "cluster": cluster}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["id"]


@pytest.fixture
def windows():
    created = []

    def make(node_uuid, open_now=True):
        tomorrow = datetime.datetime.now(datetime.timezone.utc).isoweekday() % 7 + 1
        r = requests.post(f"{API_URL}/api/v1/maintenance-windows", headers=HEADERS, timeout=10, json={
            "name": f"crun-{uuid.uuid4().hex[:6]}", "startTime": "00:00", "endTime": "23:59:59",
            "daysOfWeek": [1, 2, 3, 4, 5, 6, 7] if open_now else [tomorrow], "timezone": "UTC",
            "targetType": "node", "targetId": node_uuid})
        assert r.status_code == 200, r.text
        created.append(r.json()["id"])
    yield make
    for w in created:
        requests.delete(f"{API_URL}/api/v1/maintenance-windows/{w}", headers=HEADERS, timeout=10)


@pytest.fixture
def cluster(windows):
    """A 2-node file server cluster (no S2D) whose role prefers node 1, agents with run protocol 3, a window open now
    for both nodes. Returns (cid, first, second, ids): the run takes `first` (no role) first."""
    def make(run_version=3, open_now=True, window=True):
        tag = uuid.uuid4().hex[:6]
        cid = str(uuid.uuid4())
        n1, n2 = f"cfa{tag}", f"cfb{tag}"
        parts = {"nodes": {"ok": True, "items": [{"name": n, "state": 0, "stateName": "Up"} for n in (n1, n2)]},
                 "roles": {"ok": True, "items": [{"name": "FS-DATA", "type": 100, "typeName": "Other", "isCore": False, "state": 0,
                                                  "stateName": "Online", "ownerNode": n1, "preferredOwners": [n1, n2], "resources": []}]}}
        ids = {n: push(n, cid, f"FSCLU-{tag}", parts, run_version) for n in (n1, n2)}
        if window:
            for node_uuid in ids.values():
                windows(node_uuid, open_now)
        return cid, n2, n1, ids
    return make


def start(cid, headers=HEADERS, **options):
    return requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=headers, timeout=15,
                         json={"mode": "confirm", **options})


def run(run_id):
    r = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def jobs(hostname, kind=None):
    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{hostname}", headers=AGENT, timeout=10)
    assert r.status_code == 200, r.text
    return [j for j in r.json()["jobs"] if kind is None or kind in (j["commandType"], str(j["jobId"]))]


def answer(job, body, success=True):
    iid = job["instanceId"]
    assert requests.post(f"{API_URL}/api/v1/jobs/instances/{iid}/start", headers=AGENT, timeout=10).status_code == 200
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{iid}/result", headers=AGENT, timeout=10,
                      json={"success": success, "exitCode": 0 if success else 1, "stdout": "=== CLUSTER ===\n" + json.dumps(body)})
    assert r.status_code == 200, r.text


def preview(job, decision="would_do", reason="every check passed", booted=BOOTED_LONG_AGO):
    """The agent's fresh check before a step: the step from `from` with its preconditions"""
    p = json.loads(job["commandPayload"])
    step = p["from"]
    checks = [{"id": "others_up", "label": "Every other node is Up", "reads": "MSCluster_Node.State", "value": "all Up",
               "expected": "every other node Up", "ok": decision != "would_stop"}]
    return {"kind": "cluster_run_report", "version": 2, "runId": p["runId"], "mode": "pretend", "node": p["node"], "from": step,
            "readAt": "2026-12-17T09:05:00.000Z", "bootedAt": booted,
            "stopStep": step if decision == "would_stop" else None, "stopReason": reason if decision == "would_stop" else None,
            "steps": [{"step": step, "action": f"would {step} {p['node']}", "command": f"{step}-command '{p['node']}'",
                       "checks": checks, "decision": decision, "reason": reason, "details": None}],
            "manualContinue": [f"# continue {step} on {p['node']}"], "manualRollback": [f"# roll back {p['node']}"],
            "readMs": 300, "planMs": 1, "cpuMs": 10, "agentVersion": "0.12.2.0", "log": [], "error": None}


def step_result(job, result="done", reason="done", drained=None):
    p = json.loads(job["commandPayload"])
    state = {"nodes": "all Up", "rolesOnTarget": 0, "targetDisks": None, "storage": None, "readAt": "2026-12-17T09:06:00Z"}
    return {"kind": "cluster_step_result", "runId": p["runId"], "node": p["node"], "step": p["step"], "result": result,
            "reason": reason, "command": f"{p['step']}-command", "exitCode": 0 if result == "done" else 1, "output": "",
            "checks": [], "doneValue": "ok", "before": state, "after": state,
            "manualContinue": [f"Resume-ClusterNode -Name '{p['node']}'"], "manualRollback": [f"# roll back {p['node']}"],
            "durationMs": 1500, "readMs": 300, "cpuMs": 12, "agentVersion": "0.12.2.0", "log": [],
            **({"drained": drained} if drained is not None else {})}


def confirm(run_id, step, position, headers=HEADERS):
    return requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/confirm", headers=headers, timeout=15,
                         json={"step": step, "position": position})


def one(hostname, kind):
    """The one job of this kind (cluster jobs) or with this job id (an install: handed out as another command type)"""
    found = [j for j in jobs(hostname) if kind in (j["commandType"], str(j["jobId"]))]
    assert len(found) == 1, (hostname, kind, found)
    return found[0]


def through(run_id, host, position, plan, drained=()):
    """Takes `host` through its node steps: plan maps step -> 'confirm' | 'skip' | 'none' (no job: decided by the server);
    the drain reports `drained` as the roles it moved"""
    moved = [{"name": n, "type": 100, "core": n == "Cluster Group", "state": 0} for n in drained]
    for step in ("drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "wait_healthy", "failback"):
        how = plan.get(step, "confirm")
        if how == "none":
            continue
        if step == "wait_healthy":
            job = one(host, "cluster_step")
            # no click; the wait's settings go with it
            assert json.loads(job["commandPayload"])["healthWait"] == {"minWaitSeconds": 60, "healthyReads": 3,
                                                                       "readIntervalSeconds": 30, "stuckMinutes": 20}
            answer(job, step_result(job))
            continue
        job = one(host, "cluster_pretend")
        payload = json.loads(job["commandPayload"])
        assert payload["from"] == step and payload["updates"] == []  # nothing waits to be installed
        if step == "failback":
            assert payload["drained"] == moved  # the fresh check knows what the drain moved
        if how == "skip":
            answer(job, preview(job, "skip", "not S2D: no storage maintenance"))
            continue
        answer(job, preview(job))
        r = run(run_id)
        assert (r["state"], r["currentStep"], r["position"]) == ("waiting", step, position), r
        assert r["waiting"]["step"] == step and r["waiting"]["preview"]["decision"] == "would_do"
        assert jobs(host, "cluster_step") == []  # nothing runs before the click
        c = confirm(run_id, step, position)
        assert c.status_code == 200, c.text
        if step == "install":
            continue  # nothing waits to be installed: skipped by the server, the restart too
        job = one(host, "cluster_step")
        payload = json.loads(job["commandPayload"])
        assert payload["step"] == step
        if step == "failback":
            assert payload["roles"] == moved  # exactly the roles this run's drain moved, nothing else
        answer(job, step_result(job, drained=moved if step == "drain" else None))


NO_STORAGE = {"maintenance_on": "skip", "restart": "none", "maintenance_off": "skip"}


def test_a_confirmed_run_step_by_step_with_a_click_before_each_change(cluster):
    cid, first, second, ids = cluster()
    p = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-plan?mode=confirm", headers=HEADERS, timeout=10).json()
    assert p["canStart"] is True, p["refusals"]
    r = start(cid, maxRetriesPerNode=1, maxFailedNodes=0)
    assert r.status_code == 200, r.text
    run_id = r.json()["id"]
    assert jobs(second) == []  # one node at a time
    through(run_id, first, 1, NO_STORAGE)
    assert jobs(first) == []
    through(run_id, second, 2, NO_STORAGE, drained=("Cluster Group", "FS-DATA"))
    job = one(second, "cluster_pretend")
    assert json.loads(job["commandPayload"])["from"] == "rebalance"
    answer(job, preview(job))
    assert confirm(run_id, "rebalance", 2).status_code == 200
    job = one(second, "cluster_step")
    answer(job, step_result(job))
    r = run(run_id)
    assert (r["state"], r["outcome"]) == ("finished", "completed"), r
    assert r["settings"]["maxRetriesPerNode"] == 1 and r["settings"]["maxFailedNodes"] == 0
    results = [(x["kind"], x["step"], x["result"]) for x in r["nodes"][0]["results"]]
    assert ("confirm", "drain", "confirmed") in results and ("step_result", "drain", "done") in results
    assert ("step_result", "install", "skipped") in results and ("step_result", "restart", "skipped") in results
    drained = next(x for x in r["nodes"][0]["results"] if x["kind"] == "step_result" and x["step"] == "drain")
    assert drained["detail"]["before"]["nodes"] == "all Up" and drained["detail"]["after"]["rolesOnTarget"] == 0
    assert drained["detail"]["drained"] == []
    assert r["settings"]["drained"] == {first: [], second: [{"name": "Cluster Group", "type": 100, "core": True, "state": 0},
                                                            {"name": "FS-DATA", "type": 100, "core": False, "state": 0}]}
    text = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/text", headers=HEADERS, timeout=10).text
    assert "drain: done" in text and "before: nodes all Up" in text
    # every click is audited with the step and the node
    audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.confirm", "limit": 200}, timeout=10)
    assert audit.status_code == 200, audit.text
    clicks = [e["details"] for e in audit.json()["entries"] if e.get("resource_id") == run_id]
    clicks = [json.loads(d) if isinstance(d, str) else d for d in clicks]
    assert sorted((c["node"], c["step"]) for c in clicks) == sorted(
        [(n, s) for n in (first, second) for s in ("drain", "install", "resume", "failback")] + [(second, "rebalance")])
    assert {c["outcome"] for c in clicks} == {"confirmed"}


def test_a_failing_check_stops_before_anything_changes_and_leaves_the_manual_commands(cluster):
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    job = one(first, "cluster_pretend")
    answer(job, preview(job, "would_stop", "node X is Paused"))
    r = run(run_id)
    assert (r["state"], r["outcome"]) == ("failed", "failed") and "node X is Paused" in r["reason"]
    assert "left as it is" in r["reason"]
    assert r["stopDetail"]["step"] == "drain" and r["stopDetail"]["manualRollback"] == [f"# roll back {first}"]
    assert jobs(first) == []
    text = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/text", headers=HEADERS, timeout=10).text
    assert "To roll back by hand:" in text and f"# roll back {first}" in text


def test_a_failed_step_stops_the_run_with_the_agents_manual_commands(cluster):
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    job = one(first, "cluster_pretend")
    answer(job, preview(job))
    assert confirm(run_id, "drain", 1).status_code == 200
    job = one(first, "cluster_step")
    answer(job, step_result(job, "failed", "roles still on the node after 30 min"))
    r = run(run_id)
    assert r["state"] == "failed" and "roles still on the node" in r["reason"]
    assert r["stopDetail"]["manualContinue"] == [f"Resume-ClusterNode -Name '{first}'"]
    # never undone: no further job
    assert jobs(first) == []


def test_clicks_need_the_permission_and_must_match_what_the_run_waits_for(cluster):
    from test_cluster_runs import viewer
    cid, first, _, _ = cluster()
    _, as_viewer = viewer()
    assert start(cid, as_viewer).status_code == 403
    run_id = start(cid).json()["id"]
    # a viewer gets 403 (never the 409 of a click the run does not wait for)
    assert confirm(run_id, "drain", 1, as_viewer).status_code == 403
    assert confirm(run_id, "drain", 1).status_code == 409  # the check is not back yet
    job = one(first, "cluster_pretend")
    answer(job, preview(job))
    assert confirm(run_id, "failback", 1).status_code == 409
    assert confirm(run_id, "drain", 2).status_code == 409
    assert confirm(run_id, "drain", 1, as_viewer).status_code == 403
    assert confirm(str(uuid.uuid4()), "drain", 1).status_code == 404
    assert requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/confirm", headers=HEADERS, json={"step": "drain"},
                         timeout=10).status_code == 422
    assert requests.put(f"{API_URL}/api/v1/clusters/{cid}/kill-switch", headers=as_viewer, json={"on": True},
                        timeout=10).status_code == 403
    assert requests.put(f"{API_URL}/api/v1/settings/cluster-runs/kill-switch", headers=as_viewer, json={"on": True},
                        timeout=10).status_code == 403
    assert confirm(run_id, "drain", 1).status_code == 200
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, json={"reason": "test end"}, timeout=10)


def test_the_cluster_kill_switch_stops_between_steps_and_refuses_a_start(cluster):
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    job = one(first, "cluster_pretend")
    answer(job, preview(job))
    assert run(run_id)["state"] == "waiting"
    r = requests.put(f"{API_URL}/api/v1/clusters/{cid}/kill-switch", headers=HEADERS, json={"on": True, "reason": "storage alarm"}, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["runsStopped"][0]["id"] == run_id
    r = run(run_id)
    assert r["state"] == "stopped" and "left as it is" in r["reason"]
    assert confirm(run_id, "drain", 1).status_code == 409
    refused = start(cid)
    assert refused.status_code == 409 and "kill_switch" in [x["code"] for x in refused.json()["refusals"]]
    audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.kill_switch", "limit": 50}, timeout=10)
    assert any(e.get("resource_id") == cid for e in audit.json()["entries"]), audit.text
    state = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-settings", headers=HEADERS, timeout=10).json()
    assert state["cluster"]["on"] is True and state["cluster"]["reason"] == "storage alarm"
    # a pretend run is still allowed: it changes nothing
    pretend = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, json={"mode": "pretend"}, timeout=10)
    assert pretend.status_code == 200, pretend.text
    requests.post(f"{API_URL}/api/v1/cluster-runs/{pretend.json()['id']}/stop", headers=HEADERS, timeout=10)
    assert requests.put(f"{API_URL}/api/v1/clusters/{cid}/kill-switch", headers=HEADERS, json={"on": False}, timeout=10).status_code == 200
    again = start(cid)
    assert again.status_code == 200, again.text
    requests.post(f"{API_URL}/api/v1/cluster-runs/{again.json()['id']}/stop", headers=HEADERS, timeout=10)


def test_the_global_kill_switch_stops_a_run_while_it_runs_a_step(cluster):
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    job = one(first, "cluster_pretend")
    answer(job, preview(job))
    assert confirm(run_id, "drain", 1).status_code == 200
    step = one(first, "cluster_step")
    requests.post(f"{API_URL}/api/v1/jobs/instances/{step['instanceId']}/start", headers=AGENT, timeout=10)
    try:
        r = requests.put(f"{API_URL}/api/v1/settings/cluster-runs/kill-switch", headers=HEADERS, json={"on": True, "reason": "test"}, timeout=10)
        assert r.status_code == 200, r.text
        assert run(run_id)["state"] == "stopping"  # the running step ends first, nothing is cut off
        answer(step, step_result(step))
        r = run(run_id)
        assert r["state"] == "stopped" and "kill" in r["reason"] and jobs(first) == []
        assert start(cid).status_code == 409
    finally:
        requests.put(f"{API_URL}/api/v1/settings/cluster-runs/kill-switch", headers=HEADERS, json={"on": False}, timeout=10)


def test_no_confirmed_run_outside_a_maintenance_window_nor_with_old_agents(cluster):
    cid, _, _, _ = cluster(open_now=False)
    r = start(cid)
    assert r.status_code == 409 and {x["code"] for x in r.json()["refusals"]} == {"window_closed"}
    cid, _, _, _ = cluster(window=False)
    assert {x["code"] for x in start(cid).json()["refusals"]} == {"no_window"}
    cid, _, _, _ = cluster(run_version=2)
    r = start(cid)
    assert {x["code"] for x in r.json()["refusals"]} == {"agent_too_old"}
    pretend = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, json={"mode": "pretend"}, timeout=10)
    assert pretend.status_code == 200
    requests.post(f"{API_URL}/api/v1/cluster-runs/{pretend.json()['id']}/stop", headers=HEADERS, timeout=10)
    cid, _, _, _ = cluster()
    assert {x["code"] for x in start(cid, maxFailedNodes=5).json()["refusals"]} == {"settings"}
    r = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, json={"mode": "auto"}, timeout=10)
    assert "mode_not_available" in [x["code"] for x in r.json()["refusals"]]


def install_job(node_uuid):
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "crun install", "targetType": "device", "targetId": node_uuid, "commandType": "install_package",
        "commandData": {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())}})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def approved_kb(hostname):
    kb = f"KB58{uuid.uuid4().int % 90000 + 10000}"
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=AGENT, timeout=10, json={
        "node_id": hostname, "scan": {"status": "succeeded", "source": "wsus"},
        "patches": [{"kb_id": kb, "title": f"2026-12 Cumulative Update ({kb})", "category": "security",
                     "severity": "Critical", "update_id": str(uuid.uuid4())}]})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/patches/catalog", headers=HEADERS, params={"search": kb}, timeout=10)
    entry = next(p for p in r.json()["items"] if p["kb_id"] == kb)
    assert requests.patch(f"{API_URL}/api/v1/patches/catalog/{entry['id']}/approve", headers=HEADERS, timeout=10).status_code == 200
    return kb


def update_job(node_uuid, kbs):
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "crun updates", "targetType": "device", "targetId": node_uuid, "commandType": "patch_install",
        "commandData": {"kb_ids": kbs, "timeout": 1800}})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def job_detail(job_id):
    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def wait_for(check, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        value = check()
        if value:
            return value
        time.sleep(0.5)
    raise AssertionError("timed out")


def test_installs_only_for_the_node_at_its_install_step_then_restart_and_boot(cluster):
    cid, first, second, ids = cluster()
    run_id = start(cid, maxRetriesPerNode=1).json()["id"]
    mine, other = install_job(ids[first]), install_job(ids[second])
    kbs = sorted(approved_kb(first) for _ in range(2))
    updates = update_job(ids[first], kbs)
    # held: the run is at drain - neither node gets its installation (the node's poll hands out the run's check only)
    job = one(first, "cluster_pretend")
    assert jobs(second, other) == []
    for job_id in (mine, other):
        waiting = job_detail(job_id)["instances"][0]["waiting_detail"]
        assert waiting["wait"] == "cluster_run" and waiting["run_id"] == run_id
    answer(job, preview(job))
    assert confirm(run_id, "drain", 1).status_code == 200
    job = one(first, "cluster_step")
    answer(job, step_result(job))
    job = one(first, "cluster_pretend")
    answer(job, preview(job, "skip", "not S2D"))
    job = one(first, "cluster_pretend")
    payload = json.loads(job["commandPayload"])
    # the check before the install names what it lets through: the KB IDs of the waiting updates, else the job's name
    assert payload["from"] == "install" and payload["updates"] == ["crun install", *kbs]
    answer(job, preview(job))
    assert confirm(run_id, "install", 1).status_code == 200
    released = [x for x in run(run_id)["nodes"][0]["results"] if x["kind"] == "install"][-1]
    assert released["detail"]["updates"] == ["crun install", *kbs] and ", ".join(kbs) in released["message"]
    handed = {str(j["jobId"]): j for j in jobs(first)}
    inst = handed[str(mine)]
    upd = handed.get(str(updates))
    assert jobs(second, other) == []  # the other node still waits
    assert job_detail(other)["instances"][0]["waiting_detail"]["wait"] == "cluster_run"
    # the node's other installation ends; a failed install is tried again once all ended (maxRetriesPerNode 1)
    answer(inst, {"kind": "x"}, success=False)
    answer(upd or wait_for(lambda: jobs(first, updates))[0], {"kind": "x"})
    inst = wait_for(lambda: jobs(first, mine))[0]
    answer(inst, {"kind": "x"})
    # installed: the restart is checked and clicked
    job = wait_for(lambda: jobs(first, "cluster_pretend"))[0]
    assert json.loads(job["commandPayload"])["from"] == "restart"
    answer(job, preview(job))
    assert confirm(run_id, "restart", 1).status_code == 200
    job = one(first, "cluster_step")
    answer(job, step_result(job, "done", "restart initiated (in 30 s)"))
    assert jobs(first, "cluster_pretend") == []  # not before the node had time to go down
    job = wait_for(lambda: jobs(first, "cluster_pretend"))[0]
    assert json.loads(job["commandPayload"])["from"] == "maintenance_off"
    # its boot time is before the restart: it did not restart - the run stops there
    answer(job, preview(job, "skip", "not S2D", booted=BOOTED_LONG_AGO))
    r = run(run_id)
    assert r["state"] == "failed" and "did not restart" in r["reason"], r


def test_a_restart_followed_by_a_boot_goes_on_and_a_failed_install_beyond_max_failed_nodes_stops(cluster):
    cid, first, _, ids = cluster()
    run_id = start(cid).json()["id"]
    mine = install_job(ids[first])
    job = one(first, "cluster_pretend")
    answer(job, preview(job))
    assert confirm(run_id, "drain", 1).status_code == 200
    job = one(first, "cluster_step")
    answer(job, step_result(job))
    job = one(first, "cluster_pretend")
    answer(job, preview(job, "skip", "not S2D"))
    job = one(first, "cluster_pretend")
    answer(job, preview(job))
    assert confirm(run_id, "install", 1).status_code == 200
    inst = one(first, mine)
    answer(inst, {"kind": "x"}, success=False)
    r = wait_for(lambda: (lambda x: x if x["state"] != "running" else None)(run(run_id)))
    assert r["state"] == "failed" and "at most 0 allowed" in r["reason"], r


def test_the_restart_check_passes_when_the_node_booted_after_it(cluster):
    cid, first, _, ids = cluster()
    run_id = start(cid).json()["id"]
    mine = install_job(ids[first])
    for step, how in (("drain", "confirm"), ("maintenance_on", "skip"), ("install", "confirm")):
        job = one(first, "cluster_pretend")
        answer(job, preview(job, "skip", "not S2D") if how == "skip" else preview(job))
        if how == "confirm":
            assert confirm(run_id, step, 1).status_code == 200
            if step == "drain":
                job = one(first, "cluster_step")
                answer(job, step_result(job))
    answer(one(first, mine), {"kind": "x"})
    job = wait_for(lambda: jobs(first, "cluster_pretend"))[0]
    answer(job, preview(job))
    assert confirm(run_id, "restart", 1).status_code == 200
    job = one(first, "cluster_step")
    answer(job, step_result(job))
    job = wait_for(lambda: jobs(first, "cluster_pretend"), 30)[0]
    booted = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=1)).isoformat()
    answer(job, preview(job, "skip", "not S2D", booted=booted))
    job = one(first, "cluster_pretend")
    assert json.loads(job["commandPayload"])["from"] == "resume"
    assert run(run_id)["state"] == "running"
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10)
    r = run(run_id)
    assert r["state"] == "stopped" and "left as it is" in r["reason"]


def test_cluster_step_jobs_are_server_only(cluster):
    cid, first, _, ids = cluster()
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "x", "targetType": "device", "targetId": ids[first], "commandType": "cluster_step", "commandData": {}})
    assert r.status_code in (400, 422), r.text
