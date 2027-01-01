"""Cluster runs, confirmed mode (cluster_run_steps.py): one node at a time, one step at a time; before every changing
step a fresh check (a pretend of that step) and a click; a check that fails stops the run and leaves the node as it is
with the manual commands; a failed step stops it the same way; the kill switches: test_cluster_run_modes; no start outside a maintenance window; installs of the cluster held during a run except the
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


BUILD = "20348.2849"
# Windows Update asks before it installs and before it restarts, on every node (staged runs need it)
# no restart pending: nothing is installed on top of one; the agent says which cumulative updates wait for a restart
AU7 = {"autoInstall": False, "pendingRollups": [], "restartPending": False, "autoUpdate": "AUOptions 7: downloads by itself, notifies before install and before restart"}


def local():
    """The node's own values (cluster.local): read now, plenty of free memory, no VM - the capacity check passes; no
    Exchange, a normal access point; a restart pending (so the node has something to do even with nothing to install)"""
    return {"readAt": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"), "totalMb": 256 * 1024,
            "freeMb": 128 * 1024, "vms": [], "policy": {"locked": False, "reason": "full language mode"},
            "hyperV": False, "exchange": False, "accessPoint": 1, "restartPending": True,
            "restartReasons": ["Windows Update: RebootRequired"], "build": BUILD}


def push(hostname, cid, name, parts, run_version=9, read_at="2026-12-17T09:00:00Z", **extra):
    cluster = {"member": True, "state": "member", "name": name, "nodes": [], "s2d": False, "error": None, "runVersion": run_version,
               "inventory": {"id": cid, "idSource": "wmi", "name": name, "s2d": False, "readAt": read_at, "parts": parts},
               "local": {**local(), **extra}}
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


# the clusters the fixture made: cid -> (name, parts, run_version, local values), for a node's next inventory
CLUSTERS = {}


def repush(cid, hostname, **extra):
    """The node's next inventory: the same cluster, its own values changed (e.g. no restart pending any more)"""
    name, parts, run_version, before = CLUSTERS[cid]
    return push(hostname, cid, name, parts, run_version, **{**before, **extra})


@pytest.fixture
def cluster(windows):
    """A 2-node file server cluster (no S2D) whose role prefers node 1, agents with run protocol 7, a window open now
    for both nodes. Returns (cid, first, second, ids): the run takes `first` (no role) first."""
    def make(run_version=9, open_now=True, window=True, **extra):
        tag = uuid.uuid4().hex[:6]
        cid = str(uuid.uuid4())
        n1, n2 = f"cfa{tag}", f"cfb{tag}"
        parts = {"nodes": {"ok": True, "items": [{"name": n, "state": 0, "stateName": "Up"} for n in (n1, n2)]},
                 "roles": {"ok": True, "items": [{"name": "FS-DATA", "type": 100, "typeName": "Other", "isCore": False, "state": 0,
                                                  "stateName": "Online", "ownerNode": n1, "preferredOwners": [n1, n2], "resources": []}]}}
        ids = {n: push(n, cid, f"FSCLU-{tag}", parts, run_version, **extra) for n in (n1, n2)}
        CLUSTERS[cid] = (f"FSCLU-{tag}", parts, run_version, extra)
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


def preview(job, decision="would_do", reason="every check passed", booted=BOOTED_LONG_AGO, pending=False, untouched=None,
            precheck="would_do"):
    """The agent's fresh check before a step: the step from `from` with its preconditions, the node's own values (build,
    a pending restart: none by default), for the drain whether the node is not touched at all - and before the drain the
    cluster checks of the pretend run first (Q1; `precheck` "would_stop": one fails, the rest is not reached; None: an
    agent that sent none)"""
    p = json.loads(job["commandPayload"])
    step = p["from"]
    checks = [{"id": "others_up", "label": "Every other node is Up", "reads": "MSCluster_Node.State", "value": "all Up",
               "expected": "every other node Up", "ok": decision != "would_stop"}]
    steps = [{"step": step, "action": f"would {step} {p['node']}", "command": f"{step}-command '{p['node']}'",
              "checks": checks, "decision": decision, "reason": reason, "details": None}]
    stop_step, stop_reason = (step, reason) if decision == "would_stop" else (None, None)
    if step == "drain" and precheck is not None:
        failed = precheck == "would_stop"
        why = "nodes_up: NODE-X Down (expected every node Up)" if failed else "every check passed"
        steps.insert(0, {"step": "precheck", "action": f"would check the cluster before touching {p['node']}: 16 checks ok",
                         "command": None, "decision": precheck, "reason": why, "details": None,
                         "checks": [{"id": "nodes_up", "label": "Every node is Up", "reads": "MSCluster_Node.State",
                                     "value": "NODE-X Down" if failed else "all Up", "expected": "every node Up", "ok": not failed}]})
        if failed:
            stop_step, stop_reason = "precheck", why
            steps[1] = {**steps[1], "decision": "not_reached", "reason": "not reached: the run would stop at precheck"}
    return {"kind": "cluster_run_report", "version": 2, "runId": p["runId"], "mode": "pretend", "node": p["node"], "from": step,
            "readAt": "2026-12-17T09:05:00.000Z", "bootedAt": booted, "stopStep": stop_step, "stopReason": stop_reason,
            "steps": steps,
            "manualContinue": [f"# continue {step} on {p['node']}"], "manualRollback": [f"# roll back {p['node']}"],
            "readMs": 300, "planMs": 1, "cpuMs": 10, "agentVersion": "0.12.2.0", "log": [], "error": None,
            "local": {**local(), "restartPending": pending}, "untouched": untouched}


def step_result(job, result="done", reason="done", drained=None, **extra):
    p = json.loads(job["commandPayload"])
    state = {"nodes": "all Up", "rolesOnTarget": 0, "targetDisks": None, "storage": None, "readAt": "2026-12-17T09:06:00Z"}
    return {"kind": "cluster_step_result", "runId": p["runId"], "node": p["node"], "step": p["step"], "result": result,
            "reason": reason, "command": f"{p['step']}-command", "exitCode": 0 if result == "done" else 1, "output": "",
            "checks": [], "doneValue": "ok", "before": state, "after": state,
            "manualContinue": [f"Resume-ClusterNode -Name '{p['node']}'"], "manualRollback": [f"# roll back {p['node']}"],
            "durationMs": 1500, "readMs": 300, "cpuMs": 12, "agentVersion": "0.12.2.0", "log": [],
            **({"drained": drained} if drained is not None else {}), **extra}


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
    for step in ("drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "wait_healthy", "update_check",
                 "failback"):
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
        if step == "update_check":
            job = one(host, "cluster_step")
            # no click: the build before the run (the drain's check read it), nothing installed - restart only
            check = json.loads(job["commandPayload"])["updateCheck"]
            assert check["buildBefore"] == BUILD and check["installed"] == [] and check["restartOnly"] is True
            assert check["scanSeconds"] == 30 * 60 - 60
            answer(job, step_result(job, updateValues=[f"build: {BUILD} -> {BUILD}"]))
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
    # R3-4: the turns of this run are measured now - the next plan estimates from them (+ 5 min at least), not the limits
    turn = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-plan", headers=HEADERS, params={"mode": "confirm"},
                        timeout=10).json()["order"][0]["turn"]
    assert turn["source"] == "measured" and turn["margin"] == 300 and turn["seconds"] < 10 * 60, turn
    assert "longest turn measured on this cluster" in turn["text"]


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


def test_no_confirmed_run_outside_a_maintenance_window_nor_with_old_agents(cluster):
    cid, _, _, _ = cluster(open_now=False)
    r = start(cid)
    assert r.status_code == 409 and {x["code"] for x in r.json()["refusals"]} == {"window_closed"}
    cid, _, _, _ = cluster(window=False)
    assert {x["code"] for x in start(cid).json()["refusals"]} == {"no_window"}
    # protocol 4: pretend runs only (a confirmed run needs 6: round 7 - the cluster checks before every drain, the
    # cumulative-update list, no agent self-update during a run); protocol 5 (round 6 agents) is too old as well
    cid, _, _, _ = cluster(run_version=5)
    assert {x["code"] for x in start(cid).json()["refusals"]} == {"agent_too_old"}
    # round 8 (C8-13): protocol 6 (round 7 agents) refuses maintenance_on after every drain on Windows Server 2019+
    cid, _, _, _ = cluster(run_version=6)
    assert {x["code"] for x in start(cid).json()["refusals"]} == {"agent_too_old"}
    # round 9 (C9-4, C8-8): protocol 7 (round 8 agents) reads In Maintenance Mode (0xD016) as not in maintenance - too
    # old for every mode, a pretend run included
    # round 10 (Q1): protocol 8 (round 9 agents) reads no Health Service faults - too old for every mode as well
    for version in (7, 8):
        cid, _, _, _ = cluster(run_version=version)
        r = start(cid)
        assert {x["code"] for x in r.json()["refusals"]} == {"agent_too_old"}, version
        pretend = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, json={"mode": "pretend"}, timeout=10)
        assert pretend.status_code == 409 and {x["code"] for x in pretend.json()["refusals"]} == {"agent_too_old"}, version
    cid, _, _, _ = cluster()
    assert {x["code"] for x in start(cid, maxFailedNodes=5).json()["refusals"]} == {"settings"}
    r = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, json={"mode": "auto"}, timeout=10)
    # automatic runs: only where they were switched on (test_cluster_run_auto)
    assert "auto_not_enabled" in [x["code"] for x in r.json()["refusals"]]


def install_job(node_uuid):
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "crun install", "targetType": "device", "targetId": node_uuid, "commandType": "install_package",
        "commandData": {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())}})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def approved_kb(hostname, category="security", title="2026-12 Cumulative Update"):
    kb = f"KB58{uuid.uuid4().int % 90000 + 10000}"
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=AGENT, timeout=10, json={
        "node_id": hostname, "scan": {"status": "succeeded", "source": "wsus"},
        "patches": [{"kb_id": kb, "title": f"{title} ({kb})", "category": category,
                     "severity": "Critical" if category != "driver" else None, "update_id": str(uuid.uuid4())}]})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/patches/catalog", headers=HEADERS, params={"search": kb}, timeout=10)
    entry = next(p for p in r.json()["items"] if p["kb_id"] == kb)
    assert requests.patch(f"{API_URL}/api/v1/patches/catalog/{entry['id']}/approve", headers=HEADERS, timeout=10).status_code == 200
    return kb


def approved_kbs(hostname, specs):
    """Several approved KBs in ONE scan (a scan replaces the node's update list): specs [(kb or None, category, title)]"""
    patches = []
    for kb, category, title in specs:
        kb = kb or f"KB58{uuid.uuid4().int % 90000 + 10000}"
        patches.append({"kb_id": kb, "title": f"{title} ({kb})", "category": category,
                        "severity": "Critical" if category != "driver" else None, "update_id": str(uuid.uuid4())})
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=AGENT, timeout=10, json={
        "node_id": hostname, "scan": {"status": "succeeded", "source": "wsus"}, "patches": patches})
    assert r.status_code == 200, r.text
    for p in patches:
        r = requests.get(f"{API_URL}/api/v1/patches/catalog", headers=HEADERS, params={"search": p["kb_id"]}, timeout=10)
        entry = next(e for e in r.json()["items"] if e["kb_id"] == p["kb_id"])
        assert requests.patch(f"{API_URL}/api/v1/patches/catalog/{entry['id']}/approve", headers=HEADERS, timeout=10).status_code == 200
    return [p["kb_id"] for p in patches]


def update_job(node_uuid, kbs):
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "crun updates", "targetType": "device", "targetId": node_uuid, "commandType": "patch_install",
        "commandData": {"kb_ids": kbs, "timeout": 1800}})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def windows_update(hostname, node_uuid):
    """One approved Windows update waiting for the node - what a run installs (software never goes with a run)"""
    return update_job(node_uuid, approved_kbs(hostname, [(None, "security", "2026-12 Cumulative Update")]))


def wu_result(job, outcome="installed", success=True):
    """The agent's patch_install result: Windows Update's own outcome per KB (R3-1: only installed or already_installed
    confirms an update)"""
    kbs = json.loads(job["commandPayload"]).get("kb_ids") or []
    body = {"installed": kbs if outcome in ("installed", "already_installed") else [], "failed": [],
            "outcomes": {kb: {"outcome": outcome} for kb in kbs}}
    iid = job["instanceId"]
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{iid}/result", headers=AGENT, timeout=10,
                      json={"success": success, "exitCode": 0, "stdout": "=== MAIN COMMAND ===\n" + json.dumps(body)})
    assert r.status_code == 200, r.text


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
    kbs = sorted(approved_kbs(first, [(None, "security", "2026-12 Cumulative Update")] * 2))  # one scan: both stay listed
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
    # the check before the install names what it lets through: the KB IDs of the waiting updates, not the software
    assert payload["from"] == "install" and payload["updates"] == kbs
    answer(job, preview(job))
    assert confirm(run_id, "install", 1).status_code == 200
    released = [x for x in run(run_id)["nodes"][0]["results"] if x["kind"] == "install"][-1]
    assert released["detail"]["updates"] == kbs and ", ".join(kbs) in released["message"]
    # only the Windows updates go: the software waits on both nodes, also on the one at its install step
    assert [str(j["jobId"]) for j in jobs(first)] == [str(updates)]
    assert jobs(second, other) == []
    for job_id in (mine, other):
        assert job_detail(job_id)["instances"][0]["waiting_detail"]["wait"] == "cluster_run"
    # a failed install is tried again (maxRetriesPerNode 1)
    upd = {"commandPayload": json.dumps({"kb_ids": kbs}), "instanceId": job_detail(updates)["instances"][0]["id"]}
    wu_result(upd, outcome="failed", success=False)
    wu_result(wait_for(lambda: jobs(first, updates))[0])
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
    # its boot time is before the restart: within the restart's time limit it is not back yet (C9-8: the node may still
    # apply its update before going down) - its check goes out again; after the limit the run stops ("did not restart",
    # test_cluster_run_states_db: the restart's 30 minutes are not waited for here)
    answer(job, preview(job, "skip", "not S2D", booted=BOOTED_LONG_AGO))
    r = run(run_id)
    assert r["state"] == "running", r
    again = wait_for(lambda: jobs(first, "cluster_pretend"))[0]
    assert json.loads(again["commandPayload"])["from"] == "maintenance_off"
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, json={"reason": "test end"}, timeout=10)


def test_a_restart_followed_by_a_boot_goes_on_and_a_failed_install_beyond_max_failed_nodes_stops(cluster):
    cid, first, _, ids = cluster()
    run_id = start(cid).json()["id"]
    mine = windows_update(first, ids[first])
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
    wu_result(inst, outcome="failed", success=False)
    r = wait_for(lambda: (lambda x: x if x["state"] != "running" else None)(run(run_id)))
    assert r["state"] == "failed" and "at most 0 allowed" in r["reason"], r


def to_install(run_id, host):
    for step, how in (("drain", "confirm"), ("maintenance_on", "skip"), ("install", "confirm")):
        job = one(host, "cluster_pretend")
        answer(job, preview(job, "skip", "not S2D") if how == "skip" else preview(job))
        if how == "confirm":
            assert confirm(run_id, step, 1).status_code == 200
            if step == "drain":
                job = one(host, "cluster_step")
                answer(job, step_result(job))


@pytest.mark.parametrize("outcome", ["replaced", "not_offered", "postponed", None])
def test_r3_1_an_update_windows_update_did_not_confirm_fails_the_node(cluster, outcome):
    # R3-1 (2026-12-19): the job succeeded, but Windows Update's own result does not say "installed" for the KB (or says
    # nothing): the node failed - with maxFailedNodes 0 the run stops, the node left as it is
    cid, first, _, ids = cluster()
    kb = approved_kb(first)
    updates = update_job(ids[first], [kb])
    run_id = start(cid).json()["id"]
    to_install(run_id, first)
    job = one(first, updates)
    if outcome is None:
        answer(job, {"kind": "x"})  # a successful job without any per-KB result
    else:
        wu_result(job, outcome)
    r = wait_for(lambda: (lambda x: x if x["state"] not in ("running", "waiting") else None)(run(run_id)), 90)
    said = outcome.replace("_", " ") if outcome else "no result"
    assert r["state"] == "failed" and f"not confirmed by Windows Update: {kb} ({said})" in r["reason"], r


def test_r3_1_only_os_cumulative_updates_must_raise_the_build(cluster):
    cid, first, _, ids = cluster()
    cu, dotnet = approved_kbs(first, [(None, "security", "2026-12 Cumulative Update"),
                                      (None, "security", "2026-12 Cumulative Update for .NET Framework 3.5 and 4.8.1")])
    updates = update_job(ids[first], [cu, dotnet])
    run_id = start(cid).json()["id"]
    to_install(run_id, first)
    wu_result(one(first, updates), "already_installed")
    job = wait_for(lambda: jobs(first, "cluster_pretend"))[0]
    assert json.loads(job["commandPayload"])["from"] == "restart"
    r = run(run_id)
    assert r["settings"]["installed"][first] == sorted([cu, dotnet]) or set(r["settings"]["installed"][first]) == {cu, dotnet}
    assert r["settings"]["cumulative"][first] == [cu], r["settings"]
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10)


def test_the_restart_check_passes_when_the_node_booted_after_it(cluster):
    cid, first, _, ids = cluster()
    run_id = start(cid).json()["id"]
    mine = windows_update(first, ids[first])
    for step, how in (("drain", "confirm"), ("maintenance_on", "skip"), ("install", "confirm")):
        job = one(first, "cluster_pretend")
        answer(job, preview(job, "skip", "not S2D") if how == "skip" else preview(job))
        if how == "confirm":
            assert confirm(run_id, step, 1).status_code == 200
            if step == "drain":
                job = one(first, "cluster_step")
                answer(job, step_result(job))
    wu_result(one(first, mine))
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


def to_wait(run_id, host, pending=False):
    """Takes the first node through drain .. resume (nothing installed); returns the wait_healthy job"""
    job = one(host, "cluster_pretend")
    answer(job, preview(job, pending=pending))
    assert confirm(run_id, "drain", 1).status_code == 200
    job = one(host, "cluster_step")
    answer(job, step_result(job, drained=[]))
    job = one(host, "cluster_pretend")
    answer(job, preview(job, "skip", "not S2D"))
    job = one(host, "cluster_pretend")
    answer(job, preview(job))
    assert confirm(run_id, "install", 1).status_code == 200
    if pending:
        # nothing installed, but a restart pending: the restart is still checked and clicked
        job = one(host, "cluster_pretend")
        assert json.loads(job["commandPayload"])["from"] == "restart"
        answer(job, preview(job))
        assert confirm(run_id, "restart", 1).status_code == 200
        job = one(host, "cluster_step")
        answer(job, step_result(job))
        job = wait_for(lambda: jobs(host, "cluster_pretend"), 30)[0]
        booted = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=1)).isoformat()
        answer(job, preview(job, "skip", "not S2D", booted=booted))
    else:
        job = one(host, "cluster_pretend")
        answer(job, preview(job, "skip", "not S2D"))
    job = one(host, "cluster_pretend")
    assert json.loads(job["commandPayload"])["from"] == "resume"
    answer(job, preview(job))
    assert confirm(run_id, "resume", 1).status_code == 200
    job = one(host, "cluster_step")
    answer(job, step_result(job))
    job = one(host, "cluster_step")
    assert json.loads(job["commandPayload"])["step"] == "wait_healthy"
    return job


def test_the_update_check_runs_after_the_wait_and_the_roles_move_back_after_it(cluster):
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    wait = to_wait(run_id, first)
    answer(wait, step_result(wait))
    job = one(first, "cluster_step")
    assert json.loads(job["commandPayload"])["step"] == "update_check"
    answer(job, step_result(job, reason="no restart pending, nothing approved pending (build 20348.2849)"))
    job = one(first, "cluster_pretend")
    assert json.loads(job["commandPayload"])["from"] == "failback"
    r = run(run_id)
    done = [x for x in r["nodes"][0]["results"] if x["kind"] == "step_result" and x["step"] == "update_check"]
    assert done and done[-1]["result"] == "done"
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10)


def test_a_restart_only_node_restarts_and_the_update_check_reports_the_values(cluster):
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    wait = to_wait(run_id, first, pending=True)
    answer(wait, step_result(wait))
    job = one(first, "cluster_step")
    check = json.loads(job["commandPayload"])
    assert check["step"] == "update_check" and check["updateCheck"]["restartOnly"] is True
    values = [f"build: {BUILD} -> {BUILD}", "installed by the run: none (restart only)", "restart pending: no"]
    checks = [{"id": "restart_pending_now", "label": "No restart is pending", "reads": "registry", "value": "yes - Windows Update: RebootRequired",
               "expected": "no", "ok": False}]
    answer(job, {**step_result(job, "failed", "No restart is pending: yes (expected no); the roles are not moved back, the node is left as it is",
                               updateValues=values, build=BUILD, restartPending=True),
                 "checks": checks, "manualContinue": ["Get-HotFix", "Move-ClusterGroup -Name 'FS-DATA' -Node 'x'"]})
    r = run(run_id)
    assert (r["state"], r["outcome"]) == ("failed", "failed") and r["stopDetail"]["step"] == "update_check", r
    assert "roles are not moved back" in r["reason"] and r["stopDetail"]["manualContinue"][0] == "Get-HotFix"
    # the roles stay where they are: no failback check, no further job
    assert jobs(first) == []
    result = [x for x in r["nodes"][0]["results"] if x["kind"] == "step_result" and x["step"] == "update_check"][-1]
    assert result["detail"]["updateValues"] == values and result["detail"]["restartPending"] is True
    restart = [x for x in r["nodes"][0]["results"] if x["step"] == "restart" and x["kind"] == "confirm"]
    assert restart, "nothing installed but a restart pending: the restart was clicked, not skipped"


def test_a_stop_during_the_wait_reaches_the_agent_at_its_next_poll(cluster):
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    wait = to_wait(run_id, first)
    assert requests.post(f"{API_URL}/api/v1/jobs/instances/{wait['instanceId']}/start", headers=AGENT, timeout=10).status_code == 200
    r = requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10, json={"reason": "test"})
    assert r.status_code == 200 and r.json()["outcome"].startswith("stopping after the current step"), r.text
    # the agent's very next poll gets the stop
    cancel = one(first, "cluster_cancel")
    assert json.loads(cancel["commandPayload"]) == {"runId": run_id, "node": first, "step": "wait_healthy"}
    assert run(run_id)["state"] == "stopping"
    answer(cancel, {"kind": "x"})
    answer(wait, step_result(wait, "cancelled", "cancelled by the run's stop (the run was stopped); the node is left as it is"))
    r = run(run_id)
    assert (r["state"], r["outcome"]) == ("stopped", "stopped") and "left as it is" in r["reason"], r
    assert r["stopDetail"]["manualContinue"] and jobs(first) == []


def test_a_job_that_changes_the_node_waits_while_the_node_is_in_the_run(cluster):
    cid, first, second, ids = cluster()
    run_id = start(cid).json()["id"]
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "crun script", "targetType": "device", "targetId": ids[first], "commandType": "run",
        "commandData": {"command": "hostname"}})
    assert r.status_code == 200, r.text
    script = r.json()["id"]
    # the run's own check goes; the script waits: "node is in a cluster run"
    handed = jobs(first)
    assert [j["commandType"] for j in handed] == ["cluster_pretend"], handed
    waiting = job_detail(script)["instances"][0]
    assert waiting["status"] == "pending" and waiting["waiting_detail"]["wait"] == "cluster_run_node"
    assert waiting["waiting_detail"]["message"] == "node is in a cluster run" and waiting["waiting_detail"]["run_id"] == run_id
    # R3-5 (2026-12-19): the whole cluster is held - the other node's script waits too (and a read-only job goes)
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": "crun script 2", "targetType": "device", "targetId": ids[second], "commandType": "run",
        "commandData": {"command": "hostname"}})
    script2 = r.json()["id"]
    assert jobs(second) == []
    other = job_detail(script2)["instances"][0]["waiting_detail"]
    assert other["wait"] == "cluster_run_node" and other["message"] == "a cluster run of its cluster is active"
    assert other["run_id"] == run_id and other["atNode"] is False
    # the run ends: both scripts go, without their waiting note
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10)
    assert run(run_id)["state"] == "stopped"
    assert [str(j["jobId"]) for j in jobs(first)] == [str(script)]
    assert [str(j["jobId"]) for j in jobs(second)] == [str(script2)]
    assert job_detail(script)["instances"][0]["waiting_detail"] is None


def test_r3_5_a_pretend_run_holds_the_whole_cluster_too(cluster):
    # R3-5: a pretend run reads the cluster as a confirmed run does - no node-changing job runs on any node meanwhile
    cid, first, second, ids = cluster()
    r = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, timeout=15, json={"mode": "pretend"})
    assert r.status_code == 200, r.text
    run_id = r.json()["id"]
    made = {}
    for name in (first, second):
        r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
            "name": f"crun script {name}", "targetType": "device", "targetId": ids[name], "commandType": "powershell",
            "commandData": {"command": "Get-Date"}})
        made[name] = r.json()["id"]
    handed = jobs(first)
    assert [j["commandType"] for j in handed] == ["cluster_pretend"] and jobs(second) == []
    for name in (first, second):
        assert job_detail(made[name])["instances"][0]["waiting_detail"]["wait"] == "cluster_run_node"
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10)
    answer(handed[0], {"kind": "x"}, success=False)  # a pretend run ends after the node it evaluates (here: failed)
    assert run(run_id)["state"] in ("stopped", "failed")
    assert [str(j["jobId"]) for j in jobs(second)] == [str(made[second])]


def test_a_node_with_nothing_to_do_is_not_touched_and_a_run_where_none_has_says_so(cluster):
    cid, first, second, _ = cluster()
    run_id = start(cid).json()["id"]
    for position, host in ((1, first), (2, second)):
        job = one(host, "cluster_pretend")
        assert json.loads(job["commandPayload"])["from"] == "drain"
        answer(job, preview(job, "skip", "nothing to install and no restart pending: not touched (no drain, no restart)", untouched=True))
        assert jobs(host) == []  # no drain, no other step of that node
    r = run(run_id)
    assert (r["state"], r["outcome"]) == ("finished", "nothing_to_do"), r
    assert "nothing was done" in r["reason"]
    assert r["settings"]["untouched"] == {first: True, second: True}
    audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.confirm", "limit": 200}, timeout=10)
    assert not [e for e in audit.json()["entries"] if e.get("resource_id") == run_id]  # no click was needed


def test_q1_an_untouched_node_whose_cluster_check_fails_stops_the_confirmed_run(cluster):
    # Q1 (2026-12-19): as in the pretend run - a failing check before the drain stops the run, the untouched node too
    cid, first, second, _ = cluster()
    run_id = start(cid).json()["id"]
    job = one(first, "cluster_pretend")
    answer(job, preview(job, "skip", "nothing to install and no restart pending: not touched (no drain, no restart)", untouched=True,
                        precheck="would_stop"))
    r = run(run_id)
    assert (r["state"], r["outcome"]) == ("failed", "failed") and "the cluster checks before the drain: nodes_up: NODE-X Down" in r["reason"], r
    assert r["stopDetail"]["manualRollback"] == [f"# roll back {first}"]
    assert jobs(first) == [] and jobs(second) == []  # nothing else is sent, no node is touched
    assert r["settings"].get("untouched", {}).get(first) is not True


def test_q1_a_drain_preview_without_the_cluster_checks_stops(cluster):
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    job = one(first, "cluster_pretend")
    answer(job, preview(job, precheck=None))
    r = run(run_id)
    assert (r["state"], r["outcome"]) == ("failed", "failed") and "did not include the cluster checks" in r["reason"], r
    assert jobs(first) == []


def poll_run_state(hostname, handed=None):
    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{hostname}", headers=AGENT, timeout=10)
    assert r.status_code == 200, r.text
    if handed is not None:
        handed += r.json()["jobs"]
    return r.json()["clusterRun"]


@pytest.mark.parametrize("mode", ["confirm", "pretend"])
def test_r3_2_every_poll_tells_the_agent_whether_a_run_of_its_cluster_is_active(cluster, mode):
    # R3-2 (2026-12-19): the agent holds its self-update while a run of its cluster is active - any mode, waits included
    cid, first, second, _ = cluster()
    assert poll_run_state(first) == {"active": False} and poll_run_state(second) == {"active": False}
    r = start(cid, mode=mode)
    assert r.status_code == 200, r.text
    run_id = r.json()["id"]
    handed = []
    for host in (first, second):  # the node at its turn and the one that waits
        assert poll_run_state(host, handed) == {"active": True, "runId": run_id, "mode": mode}
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10)
    for job in handed:  # the check this poll took: answered, so the stop ends the run (pretend: after the node)
        answer(job, {"kind": "x"}, success=False)
    wait_for(lambda: run(run_id)["state"] not in ("running", "waiting", "stopping"))
    assert poll_run_state(first) == {"active": False}


def test_r3_2_a_node_the_server_does_not_know_is_never_told_no_run():
    assert poll_run_state(f"unknown-{uuid.uuid4().hex[:8]}") == {"active": None, "error": "node not known"}


def test_r3_3_drivers_and_firmware_need_the_ok_for_their_node_in_a_confirmed_run(cluster):
    cid, first, second, ids = cluster()
    driver, firmware = approved_kbs(first, [(None, "driver", "Contoso - Storage - 1.2.3"), (None, "security", "Contoso Firmware Update 2.1")])
    update_job(ids[first], [driver, firmware])
    r = start(cid)
    assert r.status_code == 409, r.text
    refused = [x for x in r.json()["refusals"] if x["code"] == "driver_needs_ok"]
    assert [(x["node"], sorted((u["kb"], u["kind"]) for u in x["updates"])) for x in refused] == \
        [(first, sorted([(driver, "driver"), (firmware, "firmware")]))], r.text
    plan = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-plan", headers=HEADERS, params={"mode": "confirm"}, timeout=10).json()
    assert [(d["node"], d["accept"]) for d in plan["driverOks"]] == [(first, first.lower())]
    # the OK for another node does not count; the OK for this node starts it - and is kept with the run
    assert any(x["code"] == "driver_needs_ok" for x in start(cid, accept={"drivers": [second]}).json()["refusals"])
    r = start(cid, accept={"drivers": [first]})
    assert r.status_code == 200, r.text
    settings = run(r.json()["id"])["settings"]
    assert settings["accept"]["drivers"] == [first.lower()] and sorted(settings["driverOks"][first]) == sorted([driver, firmware])
    requests.post(f"{API_URL}/api/v1/cluster-runs/{r.json()['id']}/stop", headers=HEADERS, timeout=10)


def test_r3_3_a_driver_update_added_after_the_start_stops_the_run_before_anything_installs(cluster):
    cid, first, _, ids = cluster()
    cu = approved_kb(first)
    update_job(ids[first], [cu])
    run_id = start(cid).json()["id"]
    _, nic = approved_kbs(first, [(cu, "security", "2026-12 Cumulative Update"), (None, "driver", "Contoso - NIC - 4.5")])
    late = update_job(ids[first], [nic])  # added after the start: no OK for it
    for step, how in (("drain", "confirm"), ("maintenance_on", "skip"), ("install", "confirm")):
        job = one(first, "cluster_pretend")
        answer(job, preview(job, "skip", "not S2D") if how == "skip" else preview(job))
        if how == "confirm":
            assert confirm(run_id, step, 1).status_code == 200
            if step == "drain":
                job = one(first, "cluster_step")
                answer(job, step_result(job))
    r = run(run_id)
    assert r["state"] == "failed" and "without the OK given at the start; nothing was installed" in r["reason"], r
    assert f"{nic} (driver: Contoso - NIC - 4.5" in r["reason"] and cu not in r["reason"]
    assert not [x for x in r["nodes"][0]["results"] if x["kind"] == "install"]  # nothing was let through
    assert late


def short_window(node_uuid, minutes_left):
    """A window open now that closes in `minutes_left` (UTC, today's weekday and the next)"""
    now = datetime.datetime.now(datetime.timezone.utc)
    start, end = now - datetime.timedelta(minutes=30), now + datetime.timedelta(minutes=minutes_left)
    r = requests.post(f"{API_URL}/api/v1/maintenance-windows", headers=HEADERS, timeout=10, json={
        "name": f"crun-short-{uuid.uuid4().hex[:6]}", "startTime": start.strftime("%H:%M"), "endTime": end.strftime("%H:%M"),
        "daysOfWeek": [start.isoweekday()], "timezone": "UTC", "targetType": "node", "targetId": node_uuid})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_r3_4_a_node_starts_only_when_its_whole_turn_fits_and_the_run_waits_for_such_a_window(cluster, windows):
    # R3-4 (2026-12-19): with no turn measured, a turn needs the sum of the time limits (6 h 22 min on C); a window with
    # 60 minutes left is too short - the run pauses before the drain, nothing is sent to the node
    cid, first, second, ids = cluster(window=False)
    short = [short_window(node_uuid, 60) for node_uuid in ids.values()]
    try:
        plan = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-plan", headers=HEADERS, params={"mode": "confirm"}, timeout=10).json()
        turn = plan["order"][0]["turn"]
        assert turn["source"] == "limits" and turn["seconds"] == 382 * 60 and turn["fitsNow"] is False, turn  # C: maintenance on 2 min
        assert turn["text"] == "6 h 22 min (no turn measured yet: the sum of the steps' time limits)"
        assert 55 * 60 <= turn["windowLeft"] <= 61 * 60
        r = start(cid)
        assert r.status_code == 200, r.text
        run_id = r.json()["id"]
        r = run(run_id)
        assert (r["state"], r["phase"], r["currentStep"]) == ("waiting", "window", "drain"), r
        assert "its turn needs 6 h 22 min" in r["windowWait"]["message"] and jobs(first) == []
        # a stop ends it at once (no step runs)
        requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10)
        assert run(run_id)["state"] == "stopped"
        # a window where all of it fits: the next upkeep round goes on with the drain's check
        run_id = start(cid).json()["id"]
        assert run(run_id)["phase"] == "window"
        for node_uuid in ids.values():
            windows(node_uuid)  # every day, all day
        job = wait_for(lambda: jobs(first, "cluster_pretend"), 90)[0]
        assert json.loads(job["commandPayload"])["from"] == "drain"
        assert any(e["kind"] == "resume" for e in timeline(run_id))
        requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10)
    finally:
        for w in short:
            requests.delete(f"{API_URL}/api/v1/maintenance-windows/{w}", headers=HEADERS, timeout=10)


def timeline(run_id):
    r = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/timeline", headers=HEADERS, params={"limit": 500}, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    return body["events"]


def test_staged_needs_nodes_that_never_restart_by_themselves_and_only_windows_updates(cluster):
    cid, _, _, _ = cluster()  # the Windows Update policy not read
    r = start(cid, staged=True)
    assert r.status_code == 409 and {x["code"] for x in r.json()["refusals"]} == {"staged_auto_install", "staged_not_read"}, r.text
    assert "Windows Update may restart the node by itself (the Windows Update policy was not read)" in r.json()["refusals"][0]["message"]
    cid, _, _, _ = cluster(autoInstall=True, pendingRollups=[])
    assert {x["code"] for x in start(cid, staged=True).json()["refusals"]} == {"staged_auto_install"}
    # AUOptions 3 asks before the installation only: Windows may still restart the node by itself
    cid, _, _, _ = cluster(autoInstall=False, autoUpdate="AUOptions 3: downloads by itself, notifies before install - installs nothing by itself", pendingRollups=[])
    assert {x["code"] for x in start(cid, staged=True).json()["refusals"]} == {"staged_auto_install"}
    cid, first, _, ids = cluster(**AU7)
    install_job(ids[first])  # software: no part of the run, so it does not stop a staged one either
    update_job(ids[first], [approved_kb(first)])
    r = start(cid, staged=True)
    assert r.status_code == 200, r.text
    requests.post(f"{API_URL}/api/v1/cluster-runs/{r.json()['id']}/stop", headers=HEADERS, json={"reason": "test end"}, timeout=10)
    cid, first, _, ids = cluster(**AU7)
    update_job(ids[first], [approved_kb(first, "driver", "Contoso - Storage - 1.2.3")])
    # R3-3: never staged - even with the OK for the node's drivers
    assert {x["code"] for x in start(cid, staged=True, accept={"drivers": [first]}).json()["refusals"]} == {"staged_driver"}
    cid, first, _, ids = cluster(**AU7)
    unknown = approved_kb(first)
    approved_kb(first)  # the next scan no longer lists it: its kind is not known any more
    update_job(ids[first], [unknown])
    refused = start(cid, staged=True, accept={"drivers": [first]}).json()["refusals"]
    assert [(x["code"], x["kb"], x["kind"]) for x in refused] == [("staged_driver", unknown, "unknown")], refused
    cid, first, _, ids = cluster(**AU7)
    update_job(ids[first], [approved_kb(first, title="2026-12 Servicing Stack Update for Windows Server")])
    assert {x["code"] for x in start(cid, staged=True).json()["refusals"]} == {"staged_driver"}
    assert start(cid, staged="yes").json()["refusals"][0]["code"] == "settings"


def installs(host, job=None, pending=True, booted=BOOTED_LONG_AGO):
    """A node of a staged run's first part, for stage(): its installation (None: nothing waits) and what it reads afterwards"""
    return {"host": host, "job": job, "pending": pending, "booted": booted}


def released(run_id, *nodes):
    """The staged run's first click, in the run's order: the first node reads the cluster, one click, then every node's agent gets
    its installation before any of them has answered. Returns those jobs."""
    assert run(run_id)["currentStep"] == "stage_install_all"
    assert [jobs(n["host"]) for n in nodes[1:]] == [[]] * (len(nodes) - 1)  # one node reads for all
    check = one(nodes[0]["host"], "cluster_pretend")
    answer(check, preview(check))
    r = run(run_id)
    assert (r["state"], r["currentStep"], [n["name"] for n in r["waiting"]["preview"]["nodes"]]) == \
        ("waiting", "stage_install_all", [n["host"] for n in nodes]), r
    assert confirm(run_id, "stage_install_all", 1).status_code == 200
    return [one(n["host"], n["job"]) for n in nodes if n["job"]]


def stage(run_id, *nodes):
    """A staged run's whole first part: all installations at the same time, one health check, every other node read"""
    for job in released(run_id, *nodes):
        wu_result(job)
    checked(*nodes)


def checked(*nodes):
    """After the installations: the first node's health check, then the others' own values"""
    first, *others = nodes
    job = wait_for(lambda: jobs(first["host"], "cluster_step"))[0]
    payload = json.loads(job["commandPayload"])
    assert payload["step"] == "wait_healthy" and "healthWait" in payload
    answer(job, {**step_result(job, restartPending=first["pending"], pendingRollups=[ROLLUP] if first["pending"] else []),
                 "bootedAt": first["booted"]})
    for n in others:
        for job in jobs(n["host"], "cluster_pretend"):  # none when the run ended with the first one
            report = preview(job, pending=n["pending"], booted=n["booted"])
            report["local"] = {**(report.get("local") or {}), **AU7, "restartPending": n["pending"],
                               "pendingRollups": [ROLLUP] if n["pending"] else []}
            answer(job, report)


ROLLUP = "Package_for_RollupFix~x~amd64~~20348.2966.1.1"


def restart_ok(run_id, headers=HEADERS):
    return requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/restart-ok", headers=headers, json={}, timeout=15)


def ready(host, pending=True, **values):
    """A node's fresh read before the first restart, or before its own turn, as after its installation (`values`: what differs)"""
    job = one(host, "cluster_pretend")
    report = preview(job, pending=pending)
    report["local"] = {**(report.get("local") or {}), **AU7, "restartPending": pending, "pendingRollups": [ROLLUP] if pending else [], **values}
    answer(job, report)
    return json.loads(job["commandPayload"])


def test_a_staged_run_installs_everywhere_first_then_restarts_node_by_node(cluster):
    cid, first, second, ids = cluster(**AU7)
    kbs = [approved_kb(first)]
    updates = update_job(ids[first], kbs)
    r = start(cid, staged=True)
    assert r.status_code == 200, r.text
    run_id = r.json()["id"]
    assert run(run_id)["settings"]["staged"] is True
    stage(run_id, installs(first, updates), installs(second, pending=False))  # nothing waits on the second: no restart needed
    # installed everywhere: nothing more happens until a person says OK
    r = run(run_id)
    assert (r["state"], r["phase"], r["stepDeadline"]) == ("waiting", "restart_ok", None) and jobs(first) == [] and jobs(second) == [], r
    assert r["settings"]["installed"] == {first: kbs} and r["settings"]["stagedPending"] == {first: True, second: False}
    assert r["restartWait"]["waiting"] is True and r["restartWait"]["nodes"] == [first] and r["restartWait"]["ok"] is None
    assert restart_ok(run_id, headers=AGENT).status_code in (401, 403)
    assert confirm(run_id, "drain", 1).status_code == 409  # a step's click is not the OK
    assert restart_ok(run_id).json()["outcome"] == "checking"
    refused = restart_ok(run_id)  # a second click
    assert refused.status_code == 409 and refused.json()["refusals"][0]["code"] == "not_waiting"
    # every node is read; another cumulative update waits on the first one: no restart, the OK is used up, the page says why
    assert ready(first, pendingRollups=[ROLLUP, "Package_for_RollupFix~x~amd64~~20348.3000.1.1"])["updates"] == []
    ready(second, pending=False)
    r = run(run_id)
    assert (r["state"], r["phase"], r["restartWait"]["ok"]) == ("waiting", "restart_ok", None), r
    assert [(p["node"], p["t"]["text"]["c"]) for p in r["restartWait"]["problems"]] == [(first, "staged.problem.rollups_changed")]
    # put right: the OK again, every node fine - then the first node's own check before its drain
    assert restart_ok(run_id).status_code == 200
    ready(first)
    ready(second, pending=False)
    assert ready(first)["from"] == "drain"
    r = run(run_id)
    assert (r["state"], r["phase"], r["currentStep"], r["position"], r["restartWait"]) == ("waiting", "confirm", "drain", 1, None), r
    events = [(e["kind"], e["result"]) for e in timeline(run_id)]
    assert events.count(("restart_ok", "confirmed")) == 2 and ("restart_check", "failed") in events
    r = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.restart_ok", "limit": 100}, timeout=10)
    assert r.status_code == 200, r.text
    # the two OKs and the refused second click, each with who
    entries = [e for e in r.json()["entries"] if e.get("resource_id") == run_id]
    assert len(entries) == 3 and all(e["details"]["by"] for e in entries), entries
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10)


def test_staged_stops_before_the_first_drain_when_an_installed_node_has_no_restart_pending(cluster):
    cid, first, second, ids = cluster(**AU7)
    updates = update_job(ids[first], [approved_kb(first)])
    run_id = start(cid, staged=True).json()["id"]
    stage(run_id, installs(first, updates, pending=False), installs(second, pending=False))
    r = run(run_id)
    assert (r["state"], r["outcome"]) == ("failed", "failed") and "no node was drained" in r["reason"], r
    assert f"{first}: no restart pending" in r["reason"] and jobs(first) == []
    # all the other node gets is the read-only look at the cluster after the run's end
    assert [j["commandType"] for j in jobs(second)] in ([], ["inventory"])


def test_staged_stops_when_a_node_restarted_by_itself(cluster):
    cid, first, second, ids = cluster(**AU7)
    updates = update_job(ids[first], [approved_kb(first)])
    run_id = start(cid, staged=True).json()["id"]
    now = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=1)).isoformat()
    stage(run_id, installs(first, updates, booted=now), installs(second, pending=False))
    r = run(run_id)
    assert r["state"] == "failed" and "restarted by itself" in r["reason"], r


def test_a_failed_staged_install_stops_or_skips_that_nodes_restart(cluster):
    cid, first, second, ids = cluster(**AU7)
    updates = update_job(ids[first], [approved_kb(first)])
    run_id = start(cid, staged=True).json()["id"]
    answer(released(run_id, installs(first, updates), installs(second))[0], {"kind": "x"}, success=False)
    r = wait_for(lambda: (lambda x: x if x["state"] not in ("running", "waiting") else None)(run(run_id)))
    assert r["state"] == "failed" and "the run stops when an installation fails" in r["reason"] and first in r["reason"], r
    cid, first, second, ids = cluster(**AU7)
    updates = update_job(ids[first], [approved_kb(first)])
    run_id = start(cid, staged=True, stagedOnFail="skip_node", maxFailedNodes=1).json()["id"]
    answer(released(run_id, installs(first, updates), installs(second))[0], {"kind": "x"}, success=False)
    checked(installs(second, pending=False))  # the health check goes to a node that did not fail
    # the rolling restarts, after the OK: the failed node is skipped (not restarted), the second node's drain is checked
    assert restart_ok(run_id).status_code == 200
    ready(first, pending=False)
    ready(second, pending=False)
    job = one(second, "cluster_pretend")
    assert json.loads(job["commandPayload"])["from"] == "drain" and jobs(first) == []
    r = run(run_id)
    assert r["settings"]["stagedFailed"] == {first: True} and r["failedNodes"] == 1, r
    skipped = [x for x in r["nodes"][0]["results"] if x["kind"] == "step_result" and x["step"] == "drain"]
    assert skipped and skipped[-1]["result"] == "skipped" and "not restarted" in skipped[-1]["message"]
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10)



def vm_local(name):
    return {"name": name, "running": True, "neededMb": 4096, "state": 2, "stateName": "Running", "stopAction": 3,
            "stopActionName": "save"}


def test_a_vm_without_role_needs_the_ok_only_on_a_node_that_restarts(windows):
    """C5-3: node b (no role: first) is not touched and runs VM-B, node a has a restart pending and runs VM-A - both no
    cluster role. A confirmed run asks only for VM-A; without that OK it does not start, with it it starts. If b turns
    out to restart after all (a restart pending since), the check before its drain stops the run: VM-B was never OK'd."""
    tag = uuid.uuid4().hex[:6]
    cid = str(uuid.uuid4())
    a, b = f"cva{tag}", f"cvb{tag}"
    parts = {"nodes": {"ok": True, "items": [{"name": n, "state": 0, "stateName": "Up"} for n in (a, b)]},
             "roles": {"ok": True, "items": [{"name": "FS-DATA", "type": 100, "typeName": "Other", "isCore": False, "state": 0,
                                              "stateName": "Online", "ownerNode": a, "preferredOwners": [a, b], "resources": []}]}}
    ids = {a: push(a, cid, f"FSCLU-{tag}", parts, vms=[vm_local("VM-A")], hyperV=True, restartPending=True),
           b: push(b, cid, f"FSCLU-{tag}", parts, vms=[vm_local("VM-B")], hyperV=True, restartPending=False)}
    for node_uuid in ids.values():
        windows(node_uuid)
    plan = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-plan", headers=HEADERS, params={"mode": "confirm"}, timeout=10).json()
    assert {v["vm"]: v["affected"] for v in plan["localVms"]} == {"VM-A": True, "VM-B": False}, plan["localVms"]
    assert [x["vm"] for x in plan["refusals"] if x["code"] == "non_clustered_vm"] == ["VM-A"], plan["refusals"]
    # without the OK for the node that restarts: refused, nothing starts
    r = start(cid)
    assert r.status_code == 409 and [x.get("vm") for x in r.json()["refusals"]] == ["VM-A"], r.text
    assert jobs(a) == [] and jobs(b) == []
    # with it: it starts (VM-B on the node that is not touched needs none)
    r = start(cid, accept={"vms": [f"{a}/vm-a"]})
    assert r.status_code == 200, r.text
    run_id = r.json()["id"]
    assert run(run_id)["plan"][0]["name"] == b
    # b has a restart pending since the plan: its fresh check before the drain says touched - VM-B was not accepted: stop
    job = one(b, "cluster_pretend")
    body = preview(job, pending=True)
    body["local"] = {**body["local"], "vms": [vm_local("VM-B")], "hyperV": True}
    answer(job, body)
    r = run(run_id)
    assert (r["state"], r["outcome"]) == ("failed", "failed"), r  # a failed check ends the run, as every failed check does
    assert "VM VM-B is no cluster role and is not accepted (stop action: save)" in r["reason"], r["reason"]
    assert "nothing was done, the node is left as it is" in r["reason"]
    assert jobs(b, "cluster_step") == []  # nothing was done to b


def test_a_node_that_stays_untouched_needs_no_ok_for_its_vm(windows):
    """C5-3: the same cluster, b still not touched at its turn: skipped without any OK; a (accepted) goes on to its click"""
    tag = uuid.uuid4().hex[:6]
    cid = str(uuid.uuid4())
    a, b = f"cua{tag}", f"cub{tag}"
    parts = {"nodes": {"ok": True, "items": [{"name": n, "state": 0, "stateName": "Up"} for n in (a, b)]},
             "roles": {"ok": True, "items": [{"name": "FS-DATA", "type": 100, "typeName": "Other", "isCore": False, "state": 0,
                                              "stateName": "Online", "ownerNode": a, "preferredOwners": [a, b], "resources": []}]}}
    ids = {a: push(a, cid, f"FSCLU-{tag}", parts, vms=[vm_local("VM-A")], hyperV=True, restartPending=True),
           b: push(b, cid, f"FSCLU-{tag}", parts, vms=[vm_local("VM-B")], hyperV=True, restartPending=False)}
    for node_uuid in ids.values():
        windows(node_uuid)
    run_id = start(cid, accept={"vms": [f"{a}/vm-a"]}).json()["id"]
    job = one(b, "cluster_pretend")
    body = preview(job, "skip", "nothing to install and no restart pending: not touched (no drain, no restart)", untouched=True)
    # what its drain would move (as the agent plans it) - C6-3: in a real run too, never shown as what happens
    next(s for s in body["steps"] if s["step"] == "drain")["details"] = ["VM VM-B (not a cluster role): not moved by the drain - goes down with the restart (stop action: save)",
                                   f"role FS-DATA -> {a}"]
    answer(job, body)
    assert jobs(b) == []
    job = one(a, "cluster_pretend")
    body = preview(job, pending=True)
    body["local"] = {**body["local"], "vms": [vm_local("VM-A")], "hyperV": True}
    answer(job, body)
    r = run(run_id)
    assert (r["state"], r["currentStep"], r["waiting"]["node"]) == ("waiting", "drain", a), r
    skipped = next(s for n in r["nodes"] if n["name"] == b for s in n["steps"] if s["step"] == "drain")
    assert skipped["details"] is None and skipped["action"] == "skipped - not touched", skipped
    assert skipped["ifTouched"]["details"][0].startswith("VM VM-B (not a cluster role)")
    text = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/text", headers=HEADERS, timeout=10).text
    assert "nothing moves: the node is not touched" in text and "goes down with the restart" not in text
    drain = next(s for n in r["nodes"] if n["name"] == a for s in n["steps"] if s["step"] == "drain")
    assert next(c for c in drain["checks"] if c["id"] == "accepted_vms")["value"] == "VM-A (stop action: save) - accepted"
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, json={"reason": "test end"}, timeout=10)


def codes(node) -> set:
    """Every code in a run text node (C7-1)"""
    if isinstance(node, dict):
        return ({node["c"]} if "c" in node else set()) | {c for v in (node.get("a") or {}).values() for c in codes(v)} \
            | {c for v in node.get("i") or [] for c in codes(v)}
    return set()


def test_c7_1_a_confirmed_runs_texts_carry_their_codes_and_the_agents(cluster):
    """C7-1 for confirmed runs: every event of the timeline comes with its code, the agent's own codes (a step's reason,
    its reads and values, the state before and after) are kept next to its English, the run's stop reason is coded
    (also a user's stop) - the run page shows them in the reader's language"""
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    job = one(first, "cluster_pretend")
    body = preview(job)
    for step in body["steps"]:  # what an agent of protocol 7 sends: each text with its code
        step["t"] = {"action": {"c": "plan.untouched", "a": {"n": {"c": "value.yes", "a": {}}}}}
    body["steps"][1]["t"]["reason"] = {"c": "check_step.all_passed", "a": {}}
    answer(job, body)
    r = run(run_id)
    assert r["waiting"]["preview"]["t"]["reason"]["c"] == "check_step.all_passed"  # the agent's code, kept
    assert confirm(run_id, "drain", 1).status_code == 200
    job = one(first, "cluster_step")
    state = {"nodes": "all Up", "rolesOnTarget": "none", "targetDisks": None, "storage": "no S2D", "readAt": "2026-12-17T09:06:00Z",
             "t": {"storage": {"c": "summary.no_s2d", "a": {}}}}
    answer(job, step_result(job, reason="nothing to do", before=state, after=state, reads=["r1"],
                            t={"reason": {"c": "exec.nothing_to_do", "a": {}}, "reads": [{"c": "health.state.healthy", "a": {}}]}))
    r = run(run_id)
    done = next(x for x in r["nodes"][0]["results"] if x["kind"] == "step_result" and x["step"] == "drain")
    assert done["detail"]["t"]["reason"]["c"] == "exec.nothing_to_do" and done["detail"]["t"]["reads"][0]["c"] == "health.state.healthy"
    assert done["detail"]["before"]["t"]["storage"]["c"] == "summary.no_s2d"
    assert done["t"]["message"]["c"] == "steps.event.step_result" and "exec.nothing_to_do" in codes(done["t"]["message"])
    confirmed = next(x for x in r["nodes"][0]["results"] if x["kind"] == "confirm")
    assert confirmed["t"]["message"]["c"] == "steps.event.confirmed"
    # a user's stop while the run waits for its next click
    job = one(first, "cluster_pretend")
    body = preview(job)
    for step in body["steps"]:
        step["t"] = {"action": {"c": "plan.untouched", "a": {}}}
    answer(job, body)
    s = requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10, json={"reason": "change freeze"})
    assert s.status_code == 200, s.text
    r = run(run_id)
    assert r["state"] == "stopped" and r["t"]["reason"]["c"] == "finish.stopped_step_because", r.get("t")
    assert r["reason"].endswith("change freeze; the node is left as it is"), r["reason"]
    # where it stopped, with the manual commands of the node's last check (the stopped panel names node and step)
    assert (r["stopDetail"]["node"], r["stopDetail"]["step"], r["stopDetail"]["position"]) == (first, "maintenance_on", 1), r["stopDetail"]
    assert r["stopDetail"]["manualRollback"] == [f"# roll back {first}"]
    events = timeline(run_id)
    assert {e["t"]["message"]["c"] for e in events if e["kind"] == "step"} == {"plan.untouched"}  # the agent's own code
    assert events and [e for e in events if not (e.get("t") or {}).get("message")] == [], \
        [(e["kind"], e["message"]) for e in events if not (e.get("t") or {}).get("message")]


def test_c7_1_a_check_stop_is_coded(cluster):
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    job = one(first, "cluster_pretend")
    answer(job, preview(job, "would_stop", "node X is Paused"))
    r = run(run_id)
    assert r["state"] == "failed" and r["t"]["reason"]["c"] == "steps.would_stop", r.get("t")


def test_c8_14_a_run_that_failed_after_its_drain_holds_every_install_of_its_cluster(cluster):
    """C8-14 (lab 2026-12-19): the run drained node A, stopped at the next check (A left Paused); right after, the gate
    released node B's waiting install. Now B's install stays held - with the reason on the job and the cluster page -
    until a read after the run shows the cluster healthy, or an admin clears the run's hold (audited)."""
    from test_cluster_runs import viewer
    cid, first, second, ids = cluster()
    run_id = start(cid).json()["id"]
    job_id = install_job(ids[second])
    assert jobs(second, job_id) == []  # the run holds the cluster
    job = one(first, "cluster_pretend")
    answer(job, preview(job))
    assert confirm(run_id, "drain", 1).status_code == 200
    job = one(first, "cluster_step")
    answer(job, step_result(job, drained=[{"name": "FS-DATA", "type": 100, "core": False, "state": 0}]))
    # the check before the next step stops the run: the node is left as it is (Paused, drained)
    job = one(first, "cluster_pretend")
    answer(job, preview(job, "would_stop", "Every virtual disk is Healthy and OK: 1 of 2 Healthy/OK (expected all)"))
    assert run(run_id)["state"] == "failed"
    # the run's end does not release B's install: the cluster was not read since
    assert jobs(second, job_id) == []
    detail = job_detail(job_id)["instances"][0]["waiting_detail"]
    assert detail["wait"] == "cluster_not_healthy", detail
    assert [p["c"] for p in detail["problems"]] == ["run_left"] and detail["problems"][0]["nodes"] == first
    assert detail["problems"][0]["run_id"] == run_id and detail["problems"][0]["state"] == "failed"
    hold = requests.get(f"{API_URL}/api/v1/clusters/{cid}/install-hold", headers=HEADERS, timeout=10).json()
    assert hold["held"] is True and hold["problems"][0]["c"] == "run_left"
    # a fresh read with A still Paused: held for that too (and still for the run until a read shows every node Up)
    parts_paused = {"nodes": {"ok": True, "items": [{"name": first, "state": 2, "stateName": "Paused", "drain": 2},
                                                    {"name": second, "state": 0, "stateName": "Up", "drain": 0}]}}
    push(first, cid, f"FSCLU-{first[3:]}", parts_paused)
    # clearing needs clusters:run (a viewer: 403 before anything else), a reason, a failed/stopped run
    _, as_viewer = viewer()
    assert requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/clear-hold", headers=as_viewer, timeout=10,
                         json={"reason": "x"}).status_code == 403
    assert requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/clear-hold", headers=HEADERS, timeout=10,
                         json={}).status_code == 422
    cleared = requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/clear-hold", headers=HEADERS, timeout=10,
                            json={"reason": "node A resumed by hand, disks checked"})
    assert cleared.status_code == 200, cleared.text
    assert requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/clear-hold", headers=HEADERS, timeout=10,
                         json={"reason": "again"}).status_code == 409
    audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.clear_hold", "limit": 50}, timeout=10)
    entry = next(e for e in audit.json()["entries"] if e.get("resource_id") == run_id)
    assert entry["details"]["reason"] == "node A resumed by hand, disks checked" and entry["details"]["state"] == "failed"
    # cleared, but the cluster's own state still holds: A is Paused in the last read
    assert jobs(second, job_id) == []
    problems = job_detail(job_id)["instances"][0]["waiting_detail"]["problems"]
    assert [(p["c"], p.get("node")) for p in problems] == [("node", first)], problems
    # A back Up in a read: B's install goes
    parts_up = {"nodes": {"ok": True, "items": [{"name": n, "state": 0, "stateName": "Up", "drain": 0} for n in (first, second)]}}
    push(first, cid, f"FSCLU-{first[3:]}", parts_up)
    assert len(wait_for(lambda: jobs(second, job_id), 90)) == 1
    assert requests.get(f"{API_URL}/api/v1/clusters/{cid}/install-hold", headers=HEADERS, timeout=10).json()["held"] is False


def run_plan(cid, mode):
    r = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-plan", headers=HEADERS, params={"mode": mode}, timeout=15)
    assert r.status_code == 200, r.text
    return {n["name"]: n for n in r.json()["order"]}


def test_c8_10_plan_pretend_and_the_confirmed_run_install_the_same_from_one_source(cluster):
    """C8-10 (lab 2026-12-19): the plan named the node's approved updates, the run installed only what waited - and a
    patch deployment's job (catalog IDs, no kb_ids) was never confirmed by R3-1. One fixture: three approved updates,
    a patch deployment of two of them for the node. Plan (confirm and pretend), the check before the install, the
    released installation, the job the agent gets, R3-1 and the update check all name exactly those two."""
    cid, first, _, ids = cluster()
    kbs = approved_kbs(first, [(None, "security", "2026-12 Cumulative Update")] * 3)
    # approved, nothing waits: the plan says so - the run installs nothing on the node
    for mode in ("confirm", "pretend"):
        node = run_plan(cid, mode)[first]
        assert node["updates"] == [] and node["installs"] == [] and sorted(node["approvedNotWaiting"]) == sorted(kbs), node
        assert node["touch"] != "install"
    catalog = {}
    for kb in kbs:
        r = requests.get(f"{API_URL}/api/v1/patches/catalog", headers=HEADERS, params={"search": kb}, timeout=10)
        catalog[kb] = next(e for e in r.json()["items"] if e["kb_id"] == kb)["id"]
    chosen = sorted(kbs[:2])
    name = f"crun-dep-{uuid.uuid4().hex[:6]}"
    r = requests.post(f"{API_URL}/api/v1/patches/deployments", headers=HEADERS, timeout=15,
                      json={"name": name, "patches": [catalog[k] for k in chosen], "node_ids": [ids[first]]})
    assert r.status_code == 200, r.text
    for mode in ("confirm", "pretend"):
        node = run_plan(cid, mode)[first]
        assert node["updates"] == chosen and node["touch"] == "install", node
        assert [(i["deployment"]["name"], i["updates"]) for i in node["installs"]] == [(name, chosen)]
        assert node["approvedNotWaiting"] == [kbs[2]]
    run_id = start(cid).json()["id"]
    job = one(first, "cluster_pretend")
    assert json.loads(job["commandPayload"])["updates"] == chosen
    answer(job, preview(job))
    assert confirm(run_id, "drain", 1).status_code == 200
    job = one(first, "cluster_step")
    answer(job, step_result(job))
    job = one(first, "cluster_pretend")
    answer(job, preview(job, "skip", "not S2D"))
    job = one(first, "cluster_pretend")
    assert json.loads(job["commandPayload"])["updates"] == chosen
    answer(job, preview(job))
    assert confirm(run_id, "install", 1).status_code == 200
    released = [x for x in run(run_id)["nodes"][0]["results"] if x["kind"] == "install"][-1]
    assert released["detail"]["updates"] == chosen
    # the agent gets the deployment's job with exactly those KB IDs; Windows Update confirms both
    inst = wait_for(lambda: [j for j in jobs(first) if j["commandType"] == "patch_install"])[0]
    assert sorted(json.loads(inst["commandPayload"])["kb_ids"]) == chosen
    wu_result(inst)
    # R3-1 confirmed the deployment's updates: the run goes on to the restart (before: "no KB" - the node failed)
    job = wait_for(lambda: jobs(first, "cluster_pretend"), 90)[0]
    assert json.loads(job["commandPayload"])["from"] == "restart", run(run_id)
    r = run(run_id)
    assert r["state"] == "running" and r["settings"]["installed"][first] == chosen, r
    # the update check after the restart judges only what this run installed (not the third approved update)
    answer(job, preview(job))
    assert confirm(run_id, "restart", 1).status_code == 200
    job = one(first, "cluster_step")
    answer(job, step_result(job))
    job = wait_for(lambda: jobs(first, "cluster_pretend"), 30)[0]
    booted = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=1)).isoformat()
    answer(job, preview(job, "skip", "not S2D", booted=booted))
    job = one(first, "cluster_pretend")
    answer(job, preview(job))
    assert confirm(run_id, "resume", 1).status_code == 200
    job = one(first, "cluster_step")
    answer(job, step_result(job))
    job = one(first, "cluster_step")
    assert json.loads(job["commandPayload"])["step"] == "wait_healthy"
    answer(job, step_result(job))
    job = one(first, "cluster_step")
    check = json.loads(job["commandPayload"])["updateCheck"]
    assert check["installed"] == chosen and sorted(check["approved"]) == chosen and check["restartOnly"] is False


def test_c8_16_a_step_the_agent_runs_in_the_background_holds_no_read_only_job(cluster):
    # C8-16: the agent's poller stays live during wait_healthy (ClusterBackgroundStep): a read-only job of the node is
    # not shown as waiting behind it; a job that changes the node shows the run's hold, not "waits behind"
    cid, first, _, ids = cluster()
    run_id = start(cid).json()["id"]
    wait = to_wait(run_id, first)
    assert requests.post(f"{API_URL}/api/v1/jobs/instances/{wait['instanceId']}/start", headers=AGENT, timeout=10).status_code == 200
    made = {}
    for kind, data in (("inventory", {}), ("powershell", {"command": "Get-Date"})):
        r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
            "name": f"c8-16 {kind}", "targetType": "device", "targetId": ids[first], "commandType": kind, "commandData": data})
        assert r.status_code == 200, r.text
        made[kind] = r.json()["id"]
    inventory = job_detail(made["inventory"])["instances"][0]
    assert inventory["status"] == "pending" and inventory["waits_behind"] is None
    jobs(first)  # the poll: the inventory goes, the script is held by the run
    script = job_detail(made["powershell"])["instances"][0]
    assert script["waiting_detail"]["wait"] == "cluster_run_node" and script["waits_behind"] is None
    assert job_detail(made["inventory"])["instances"][0]["waits_behind"] is None
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10)


def test_c8_15_after_a_change_another_node_reads_the_cluster_and_the_page_says_the_read_is_older(cluster):
    """C8-15 (lab 2026-12-19): the cluster page showed the read of 21:16 after the run's drain of 21:22. After each
    changing step the server asks a node that is neither the run's current nor its next one for a fresh read (a
    read-only inventory job, one at a time) - here, with 2 nodes, none during the run: the other node is the next one,
    and its agent runs one job at a time. At the run's end the other node reads. Until a newer read came, the page says
    the read is older than the run's change."""
    cid, first, second, ids = cluster()
    run_id = start(cid).json()["id"]
    job = one(first, "cluster_pretend")
    answer(job, preview(job))
    assert confirm(run_id, "drain", 1).status_code == 200
    job = one(first, "cluster_step")
    answer(job, step_result(job))
    # neither the drained node nor the next one gets a read: the run's next check must not wait behind it
    assert [j for j in jobs(second) if j["commandType"] == "inventory"] == []
    assert [j for j in jobs(first) if j["commandType"] == "inventory"] == []
    hold = requests.get(f"{API_URL}/api/v1/clusters/{cid}/install-hold", headers=HEADERS, timeout=10).json()
    assert hold["changedSince"]["step"] == "drain" and hold["changedSince"]["node"] == first and hold["changedSince"]["runId"] == run_id
    # the run's end: the other node reads; nothing goes to the node the run stopped at
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10)
    assert run(run_id)["state"] in ("stopped", "stopping")
    reads = [j for j in jobs(second) if j["commandType"] == "inventory"]
    assert len(reads) == 1 and jobs(first) == []
    # the read comes (the agent pushes its inventory): no change since
    parts = {"nodes": {"ok": True, "items": [{"name": first, "state": 2, "stateName": "Paused", "drain": 2},
                                             {"name": second, "state": 0, "stateName": "Up", "drain": 0}]}}
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    push(second, cid, f"FSCLU-{first[3:]}", parts, read_at=now)
    hold = requests.get(f"{API_URL}/api/v1/clusters/{cid}/install-hold", headers=HEADERS, timeout=10).json()
    # read after the run: no change since; still held - the read shows the drained node Paused
    assert hold["changedSince"] is None and hold["held"] is True
    assert [p["c"] for p in hold["problems"]] == ["node"], hold
