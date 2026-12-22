"""Cluster runs, pretend mode (cluster_run.py): the plan with its order and reasons, refusals (Windows CAU configured, a
node paused, an agent that does not know runs), permissions (a viewer can read but never start or stop, and gets 403
before any 409), one node at a time, the node reports, the end (would_stop / would_complete), the run page, the text, the
paged timeline, the diagnostics, the stop, a failed node, one run per cluster, and that the job type is server-only.
The agents are simulated through the agent API with fake reports (invented names)."""
import json
import os
import random
import threading
import uuid
from datetime import datetime, timedelta, timezone

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
TOKEN = os.getenv("TEST_ADMIN_TOKEN", "")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
ADMIN = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
AGENT = {"X-API-Key": API_KEY or "", "Content-Type": "application/json"}
WINDOWS = {"name": "Microsoft Windows Server 2025 Datacenter"}


def nodes_part(names, paused=()):
    return {"ok": True, "ms": 8, "items": [{"name": n, "state": 2 if n in paused else 0,
                                             "stateName": "Paused" if n in paused else "Up"} for n in names]}


def roles_part(roles):
    return {"ok": True, "ms": 12, "items": [
        {"name": name, "type": type_, "typeName": "Virtual machine" if type_ == 111 else "Other", "isCore": False, "state": 0,
         "stateName": "Online", "ownerNode": owner, "preferredOwners": preferred, "resources": []}
        for name, owner, preferred, type_ in roles]}


FRESH = object()


def local(free_gb=64, vms=(), **extra):
    """The node's own values as the agent sends them (cluster.local): read now, memory in MB, its VMs, Hyper-V, Exchange
    (not installed), the access point (a normal cluster), no restart pending"""
    return {"readAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "totalMb": 256 * 1024,
            "freeMb": free_gb * 1024, "vms": [{"name": n, "running": True, "neededMb": gb * 1024, "state": 2,
                                              "stateName": "Running", "stopAction": 3, "stopActionName": "save"} for n, gb in vms],
            "policy": {"locked": False, "reason": "full language mode"}, "hyperV": bool(vms), "exchange": False,
            "accessPoint": 1, "restartPending": False, "build": "20348.2849", **extra}


def push(hostname, cid, name, read_at, parts, run_version=9, s2d=False, local_values=FRESH):
    cluster = {"member": True, "state": "member", "name": name, "nodes": [], "s2d": s2d, "error": None,
               "inventory": {"id": cid, "idSource": "wmi", "name": name, "s2d": s2d, "readAt": read_at, "parts": parts}}
    if run_version is not None:
        cluster["runVersion"] = run_version
    if local_values is not None:
        cluster["local"] = local() if local_values is FRESH else local_values
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "system": {"os": WINDOWS, "cluster": cluster}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def file_server_cluster(roles=None, paused=(), run_version=9, extra_roles=()):
    """A 2-node file server cluster whose role prefers node 1; both nodes report"""
    tag = uuid.uuid4().hex[:6]
    cid = str(uuid.uuid4())
    n1, n2 = f"fsa{tag}", f"fsb{tag}"
    parts = {"nodes": nodes_part([n1, n2], paused),
             "roles": roles_part((roles or [("FS-DATA", n1, [n1, n2], 100)]) + list(extra_roles))}
    ids = {n1: push(n1, cid, f"FSCLU-{tag}", "2026-12-17T09:00:00Z", parts, run_version),
           n2: push(n2, cid, f"FSCLU-{tag}", "2026-12-17T09:00:00Z", parts, run_version)}
    return cid, n1, n2, ids


def plan(cid, headers=HEADERS):
    return requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-plan", headers=headers, timeout=10)


def start(cid, headers=HEADERS, mode="pretend", accept=None):
    body = {"mode": mode, "note": "compare with scripts"}
    if accept is not None:
        body["accept"] = accept
    return requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=headers, json=body, timeout=15)


def run(run_id):
    r = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def pending(hostname):
    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{hostname}", headers=AGENT, timeout=10)
    assert r.status_code == 200, r.text
    return [j for j in r.json()["jobs"] if j["commandType"] == "cluster_pretend"]


def report(job, stop_step=None, error=None):
    payload = json.loads(job["commandPayload"])
    steps = [{"step": "precheck", "action": f"would check the cluster before touching {payload['node']}", "command": None,
              "checks": [{"id": "nodes_up", "label": "Every node is Up", "reads": "MSCluster_Node.State", "value": "all Up",
                          "expected": "every node Up", "ok": stop_step is None}],
              "decision": "would_stop" if stop_step else "would_do", "reason": "x" if stop_step else "every check passed", "details": None},
             {"step": "drain", "action": f"would drain {payload['node']}", "command": f"Suspend-ClusterNode -Name '{payload['node']}' -Drain -Wait",
              "checks": [], "decision": "not_reached" if stop_step else "would_do", "reason": "r", "details": ["role FS-DATA would move"]}]
    return {"kind": "cluster_run_report", "version": 1, "runId": payload["runId"], "mode": "pretend", "node": payload["node"],
            "readAt": "2026-12-17T09:05:00.000Z", "stopStep": stop_step, "stopReason": "a node is paused" if stop_step else None,
            "steps": [] if error else steps, "readMs": 640, "planMs": 1, "cpuMs": 20, "partMs": {"nodes": 8, "roles": 12},
            "agentVersion": "0.12.2.0", "log": [f"line for {payload['node']}"], "error": error}


def answer(job, body, success=True):
    iid = job["instanceId"]
    assert requests.post(f"{API_URL}/api/v1/jobs/instances/{iid}/start", headers=AGENT, timeout=10).status_code == 200
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{iid}/result", headers=AGENT, timeout=10,
                      json={"success": success, "exitCode": 0 if success else 1, "stdout": "=== CLUSTER ===\n" + json.dumps(body),
                            "stderr": body.get("error") or ""})
    assert r.status_code == 200, r.text


def viewer():
    name = f"crun-viewer-{uuid.uuid4().hex[:8]}"
    password = f"Crun-{uuid.uuid4().hex[:10]}9!"
    r = requests.post(f"{API_URL}/api/v1/users", headers=HEADERS, json={"username": name, "password": password}, timeout=10)
    assert r.status_code in (200, 201), r.text
    user_id = r.json()["id"]
    assert requests.post(f"{API_URL}/api/v1/users/{user_id}/roles/viewer", headers=HEADERS, timeout=10).status_code == 200
    login = requests.post(f"{API_URL}/api/v1/auth/login", json={"username": name, "password": password}, timeout=10)
    assert login.status_code == 200, login.text
    return user_id, {"Authorization": f"Bearer {login.json()['access_token']}", "Content-Type": "application/json"}


def test_a_pretend_run_one_node_at_a_time_to_its_end():
    cid, n1, n2, ids = file_server_cluster()
    p = plan(cid).json()
    assert p["canStart"] is True and p["refusals"] == []
    # the least to move first: node 2 owns nothing, node 1 the file server role
    assert [n["name"] for n in p["order"]] == [n2, n1]
    assert p["order"][1]["preferredOf"] == ["FS-DATA"] and p["order"][1]["reason"] == \
        "1 role to move (FS-DATA); the least to move first"   # C6-4: no Hyper-V on the nodes: no VM in the reason
    # no Hyper-V: the role types, not the capacity, say what moves
    assert p["hyperV"] is False and p["hyperVState"] == "no" and [(t["label"], t["count"]) for t in p["roleTypes"]] == [("File Server", 1)]
    # nothing approved and no restart pending: a real run would not touch either node
    assert p["localVms"] == [] and p["fixedOrder"] is None and p["nothingToDo"] is True

    r = start(cid, ADMIN)
    assert r.status_code == 200, r.text
    run_id = r.json()["id"]
    assert r.json()["mode"] == "pretend" and [n["name"] for n in r.json()["plan"]] == [n2, n1]
    # one node at a time: only the first node has a job
    first = pending(n2)
    assert len(first) == 1 and pending(n1) == []
    payload = json.loads(first[0]["commandPayload"])
    assert (payload["mode"], payload["node"], payload["position"], payload["count"], payload["last"]) == ("pretend", n2, 1, 2, False)
    assert payload["runId"] == run_id and payload["clusterId"] == cid and payload["maintenanceWaitSeconds"] == 120
    assert payload["updates"] == []  # no approved update is pending on the node
    assert payload["next"] == n1  # the next node: roles waiting on it are cleared from it when they move back
    # a second run of the same cluster is refused while this one is active
    again = start(cid, ADMIN)
    assert again.status_code == 409 and again.json()["refusals"][0]["code"] == "run_active"

    answer(first[0], report(first[0]))
    second = pending(n1)
    assert len(second) == 1 and json.loads(second[0]["commandPayload"])["last"] is True
    assert json.loads(second[0]["commandPayload"])["next"] is None
    answer(second[0], report(second[0], stop_step="precheck"))

    detail = run(run_id)
    assert (detail["state"], detail["outcome"]) == ("finished", "would_stop")
    assert detail["reason"] == f"a real run would stop at {n1} (precheck)"
    assert detail["wouldStop"] == [{"node": n1, "position": 2, "step": "precheck", "reason": "a node is paused"}]
    assert [n["name"] for n in detail["nodes"]] == [n2, n1]
    node = detail["nodes"][0]
    assert node["report"]["result"] == "would_complete" and node["report"]["detail"]["readMs"] == 640
    assert node["report"]["detail"]["cpuText"] == "20 ms"  # C4-3: one tick or more: the value
    assert "log" not in node["report"]["detail"]  # the log excerpt is in the diagnostics, not on the page
    assert [s["step"] for s in node["steps"]] == ["precheck", "drain"]
    assert node["steps"][0]["checks"][0]["value"] == "all Up" and node["steps"][1]["details"] == ["role FS-DATA would move"]
    # the server's capacity check joins the drain step: no Hyper-V on the cluster's nodes, nothing to fit (C6-4: no VM)
    capacity = node["steps"][1]["checks"][-1]
    assert capacity["id"] == "capacity" and capacity["ok"] is True and capacity["value"] == f"{n2}: no Hyper-V: memory not needed for moves"
    assert capacity["label"] == "Fits on the others (checked by the server)"
    assert detail["nodes"][1]["steps"][0]["decision"] == "would_stop"
    assert detail["startedBy"] == "admin" and detail["finishedAt"]

    text = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/text", headers=HEADERS, timeout=10)
    assert text.status_code == 200 and text.headers["content-type"].startswith("text/plain")
    assert "pretend (read-only: nothing on the cluster was changed)" in text.text
    assert f"      > Suspend-ClusterNode -Name '{n2}' -Drain -Wait" in text.text
    assert "      FAIL nodes_up: all Up" in text.text

    # the timeline: every event, paged
    t = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/timeline", headers=HEADERS, params={"limit": 3}, timeout=10).json()
    # start, 2 x (dispatch, report, 2 steps), finish
    assert t["total"] == 10 and len(t["events"]) == 3
    assert [e["kind"] for e in t["events"]] == ["start", "dispatch", "report"]
    last = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/timeline", headers=HEADERS,
                        params={"limit": 3, "offset": t["total"] - 1}, timeout=10).json()
    assert last["events"][0]["kind"] == "finish" and last["events"][0]["result"] == "would_stop"

    diag = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/diagnostics", headers=HEADERS, timeout=10)
    assert diag.status_code == 200 and f'cluster-run-{run_id}.json' in diag.headers["content-disposition"]
    body = diag.json()
    assert body["versions"] == {"agents": {n2: "0.12.2.0", n1: "0.12.2.0"}, "runProtocol": 9}
    assert [a["lines"] for a in body["agentLogs"]] == [[f"line for {n2}"], [f"line for {n1}"]]
    assert body["timelineTotal"] == t["total"] and body["text"] == text.text

    runs = requests.get(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, timeout=10).json()
    assert runs["total"] == 1 and runs["runs"][0]["id"] == run_id and runs["runs"][0]["nodes"] == 2
    link = requests.get(f"{API_URL}/api/v1/nodes/{ids[n1]}/cluster-run", headers=HEADERS, timeout=10).json()
    assert link["clusterId"] == cid and link["run"]["id"] == run_id and link["run"]["outcome"] == "would_stop"

    audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.start", "limit": 50}, timeout=10)
    assert audit.status_code == 200, audit.text
    entries = [e for e in audit.json()["entries"] if e["action"] == "cluster_run.start" and e.get("resource_id") == run_id]
    assert entries, audit.text


def test_a_viewer_reads_but_never_starts_or_stops_and_is_refused_before_any_409():
    cid, n1, n2, _ = file_server_cluster(extra_roles=[("CAU-ROLE", "x", None, 117)])
    user_id, headers = viewer()
    try:
        assert plan(cid, headers).status_code == 200
        # Windows CAU is configured: an admin gets 409, the viewer 403 (authorize first)
        assert start(cid, headers).status_code == 403
        refused = start(cid, ADMIN)
        assert refused.status_code == 409
        assert [r["code"] for r in refused.json()["refusals"]] == ["cau_configured"]
        assert requests.post(f"{API_URL}/api/v1/cluster-runs/{uuid.uuid4()}/stop", headers=headers, json={}, timeout=10).status_code == 403
    finally:
        requests.delete(f"{API_URL}/api/v1/users/{user_id}", headers=HEADERS, timeout=10)


def test_refusals_paused_node_and_old_agents():
    cid, n1, n2, _ = file_server_cluster()
    # node 1 paused: reported, never touched
    cid_p, a1, a2, _ = file_server_cluster()
    push(a1, cid_p, "P", "2026-12-17T10:00:00Z", {"nodes": nodes_part([a1, a2], paused=[a1])})
    r = start(cid_p, ADMIN)
    assert r.status_code == 409 and [x["code"] for x in r.json()["refusals"]] == ["node_not_up"]
    assert r.json()["refusals"][0]["message"] == f"node {a1} is Paused: reported, not touched"
    # agents that do not know cluster runs
    cid_o, o1, o2, _ = file_server_cluster(run_version=None)
    p = plan(cid_o).json()
    assert p["canStart"] is False and {x["code"] for x in p["refusals"]} == {"agent_too_old"}
    assert start(cid_o, ADMIN).status_code == 409
    # agents of the first pretend version (no memory, VMs or PowerShell lockdown): too old
    cid_1, _, _, _ = file_server_cluster(run_version=1)
    assert {x["code"] for x in plan(cid_1).json()["refusals"]} == {"agent_too_old"}
    # agents before round 3 (no stop action, build, pending restart, Exchange): too old
    cid_2, _, _, _ = file_server_cluster(run_version=2)
    assert {x["code"] for x in plan(cid_2).json()["refusals"]} == {"agent_too_old"}
    # only pretend runs in this version; an unknown cluster is 404
    assert start(cid, ADMIN, mode="auto").status_code == 409
    assert start(str(uuid.uuid4()), ADMIN).status_code == 404


def test_stop_before_the_node_picked_up_its_job_and_a_failed_node():
    cid, n1, n2, _ = file_server_cluster()
    run_id = start(cid, ADMIN).json()["id"]
    r = requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=ADMIN, json={"reason": "window over"}, timeout=10)
    assert r.status_code == 200 and r.json()["outcome"] == "stopped"
    assert (r.json()["state"], r.json()["alreadyEnded"]) == ("stopped", False)
    d = run(run_id)
    assert (d["state"], d["outcome"], d["stopRequestedBy"]) == ("stopped", "stopped", "admin")
    assert d["reason"] == f"stopped by admin before {n2} was evaluated: window over"
    assert pending(n2) == []  # the job was cancelled before an agent took it
    # a second stop (the page clicked after the run had ended): 200, says it had ended, changes nothing
    again = requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=ADMIN, json={}, timeout=10)
    assert again.status_code == 200
    assert again.json() == {"id": run_id, "outcome": "not active (stopped)", "state": "stopped", "alreadyEnded": True}
    assert run(run_id)["reason"] == d["reason"]
    audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.stop", "limit": 50}, timeout=10)
    assert any(e.get("resource_id") == run_id for e in audit.json()["entries"])

    # a new run may start now; its first node cannot be evaluated: the run fails with the reason
    run_id = start(cid, ADMIN).json()["id"]
    job = pending(n2)[0]
    answer(job, report(job, error="the cluster could not be read: this machine is not a failover cluster node"), success=False)
    d = run(run_id)
    assert (d["state"], d["outcome"]) == ("failed", "failed")
    assert d["reason"] == f"{n2} could not be evaluated: the cluster could not be read: this machine is not a failover cluster node"
    assert pending(n1) == []


def test_stop_while_a_node_is_evaluated_ends_after_it():
    cid, n1, n2, _ = file_server_cluster()
    run_id = start(cid, ADMIN).json()["id"]
    job = pending(n2)[0]
    assert requests.post(f"{API_URL}/api/v1/jobs/instances/{job['instanceId']}/start", headers=AGENT, timeout=10).status_code == 200
    r = requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=ADMIN, json={}, timeout=10)
    assert r.json()["outcome"] == "stopping after the current node" and run(run_id)["state"] == "stopping"
    assert (r.json()["state"], r.json()["alreadyEnded"]) == ("stopping", False)
    answer(job, report(job))
    d = run(run_id)
    assert (d["state"], d["outcome"]) == ("stopped", "stopped") and d["reason"] == f"stopped by admin after {n2}"
    assert d["nodes"][0]["report"]["result"] == "would_complete" and pending(n1) == []


def test_two_starts_at_once_make_one_run():
    cid, _, _, _ = file_server_cluster()
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(start(cid, ADMIN).status_code)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(answers) == [200, 409, 409, 409], answers


def test_the_job_type_cannot_be_created_by_hand():
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10,
                      json={"name": "x", "targetType": "device", "targetId": str(uuid.uuid4()), "commandType": "cluster_pretend",
                            "commandData": {"mode": "pretend"}})
    assert r.status_code in (400, 422), r.text


def s2d_cluster(values, vm_roles):
    """A 3-node cluster with VM roles; values: each node's own values (cluster.local), in node order"""
    tag = uuid.uuid4().hex[:6]
    cid = str(uuid.uuid4())
    names = [f"hva{tag}", f"hvb{tag}", f"hvc{tag}"]
    roles = [(vm, names[owner], [names[p] for p in preferred], 111) for vm, owner, preferred in vm_roles]
    parts = {"nodes": nodes_part(names), "roles": roles_part(roles)}
    ids = {n: push(n, cid, f"HVCLU-{tag}", "2026-12-17T09:00:00Z", parts, local_values=v) for n, v in zip(names, values)}
    return cid, names, ids, parts


def finish_run(run_id, names):
    """Answers every node's pretend job with a report whose own checks all pass"""
    for name in names:
        jobs = pending(name)
        if not jobs:
            break
        answer(jobs[0], report(jobs[0]))
    return run(run_id)


def test_capacity_n_minus_one_and_the_drain_stop():
    # node b runs a 48 GB VM; a has 40 GB free, c 20 GB (4 GB kept per node): it does not fit anywhere
    cid, (a, b, c), ids, parts = s2d_cluster([local(40), local(64, [("VMBIG", 48)]), local(20)], [("VMBIG", 1, [1, 0])])
    p = plan(cid).json()
    fits = {f["node"]: f for f in p["capacity"]}
    assert fits[a]["ok"] is True and fits[c]["ok"] is True, fits
    assert fits[b]["ok"] is False and "VMBIG (48.0 GB) fits on no other node" in fits[b]["value"], fits[b]
    # a pretend run starts and reports it; a changing run is refused (with the capacity among the reasons)
    assert p["canStart"] is True
    refusals = plan_mode(cid, "confirm")["refusals"]
    codes = [x["code"] for x in refusals]
    assert "capacity" in codes, codes
    # C7-1: the capacity's value is the server's own text: it comes with its code (the plan shows it translated)
    capacity = next(x for x in refusals if x["code"] == "capacity")
    assert capacity["t"]["value"]["c"] == "cap.node" and capacity["value"] == fits[b]["value"], capacity
    run_id = start(cid, ADMIN).json()["id"]
    d = finish_run(run_id, [n["name"] for n in run(run_id)["plan"]])
    assert (d["state"], d["outcome"]) == ("finished", "would_stop")
    stop = next(w for w in d["wouldStop"] if w["node"] == b)
    assert stop["step"] == "drain" and stop["reason"].startswith("the VMs do not fit: ")
    node_b = next(n for n in d["nodes"] if n["name"] == b)
    drain = next(s for s in node_b["steps"] if s["step"] == "drain")
    assert drain["decision"] == "would_stop" and drain["checks"][-1]["id"] == "capacity" and drain["checks"][-1]["ok"] is False

    # the node's own values are stored per node: a report without them keeps the last ones; fresh ones that fit: ok
    push(b, cid, "x", "2026-12-17T09:10:00Z", parts, local_values=None)
    assert {f["node"]: f["ok"] for f in plan(cid).json()["capacity"]}[b] is False
    push(a, cid, "x", "2026-12-17T09:10:00Z", parts, local_values=local(96))
    fits = {f["node"]: f for f in plan(cid).json()["capacity"]}
    assert fits[b]["ok"] is True and fits[b]["value"].startswith(f"{b}: fits on the others - once these VMs have moved: {a} keeps 48.0 GB free, "
                                                                 f"{c} keeps 20.0 GB free (1 running VM role, 48.0 GB"), fits[b]
    assert fits[b]["moves"] == [{"vm": "VMBIG", "mb": 48 * 1024, "to": a, "clustered": True, "estimated": False}]


def test_capacity_unknown_is_never_fine():
    cid, (a, b, c), _, _ = s2d_cluster([local(64), None, local(64)], [("VM1", 1, [1, 0])])
    fits = {f["node"]: f for f in plan(cid).json()["capacity"]}
    assert fits[b]["ok"] is None and "were not reported" in fits[b]["value"]
    # and for the other nodes too: b is a destination whose free memory is unknown
    assert fits[a]["ok"] is None and fits[a]["value"].startswith(f"{b}: ")


def plan_mode(cid, mode):
    r = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-plan", headers=HEADERS, params={"mode": mode}, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def test_related_clusters_one_run_at_a_time_and_the_plan_says_so():
    # a guest cluster: its two nodes are VMs (roles) on a host cluster
    gid, g1, g2, _ = file_server_cluster()
    tag = uuid.uuid4().hex[:6]
    hid = str(uuid.uuid4())
    hosts = [f"hha{tag}", f"hhb{tag}"]
    parts = {"nodes": nodes_part(hosts), "roles": roles_part([(g1, hosts[0], [hosts[0]], 111), (g2, hosts[1], [hosts[1]], 111)])}
    for h in hosts:
        push(h, hid, f"HOSTCLU-{tag}", "2026-12-17T09:00:00Z", parts,
             local_values=local(64, [(g1 if h == hosts[0] else g2, 8)]))
    host_plan = plan(hid).json()
    assert [(r["relation"], r["clusterId"], sorted(r["nodes"])) for r in host_plan["related"]] == [("guest", gid, sorted([g1, g2]))]
    # C6-2: neither host node has anything to do - the guest nodes are not moved, and the note says so
    assert host_plan["related"][0]["note"].endswith(f"are VMs on this cluster - not moved: no node that hosts them "
                                                    f"({hosts[0]}, {hosts[1]}) is touched"), host_plan["related"][0]["note"]
    assert host_plan["related"][0]["moving"] == [] and host_plan["related"][0]["hosts"] == {g1: hosts[0], g2: hosts[1]}
    # the first host has a restart pending: it is drained - its guest node moves live, the other not
    push(hosts[0], hid, f"HOSTCLU-{tag}", "2026-12-17T09:00:00Z", parts, local_values=local(64, [(g1, 8)], restartPending=True))
    rel = plan(hid).json()["related"][0]
    assert (rel["moving"], rel["staying"]) == ([g1], [g2])
    assert rel["note"].endswith(f"- {g1} move live during this run; {g2} not moved (their host is not touched)"), rel["note"]
    push(hosts[0], hid, f"HOSTCLU-{tag}", "2026-12-17T09:00:00Z", parts, local_values=local(64, [(g1, 8)]))
    guest_plan = plan(gid).json()
    assert [(r["relation"], r["clusterId"]) for r in guest_plan["related"]] == [("host", hid)]

    # a pretend run of the guest cluster: the host cluster may not start one, and the other way round
    run_id = start(gid, ADMIN).json()["id"]
    refused = start(hid, ADMIN)
    assert refused.status_code == 409 and [x["code"] for x in refused.json()["refusals"]] == ["related_run_active"]
    assert refused.json()["refusals"][0]["runId"] == run_id
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=ADMIN, json={}, timeout=10)
    host_run = start(hid, ADMIN)
    assert host_run.status_code == 200, host_run.text
    assert [x["code"] for x in start(gid, ADMIN).json()["refusals"]] == ["related_run_active"]
    d = run(host_run.json()["id"])
    assert d["settings"]["related"][0]["clusterId"] == gid and d["settings"]["related"][0]["staying"] == sorted([g1, g2])
    # the run shows the guest cluster's node states as its agents last reported them (the wait step's view)
    guest = d["guests"]
    assert [(x["clusterId"], x["ok"], [(n["name"], n["state"], n["stateName"]) for n in x["nodes"]]) for x in guest] == \
        [(gid, True, sorted([(g1, 0, "Up"), (g2, 0, "Up")]))] and guest[0]["readAt"]
    text = requests.get(f"{API_URL}/api/v1/cluster-runs/{d['id']}/text", headers=HEADERS, timeout=10).text
    assert "Related clusters:\n  guest cluster " in text
    requests.post(f"{API_URL}/api/v1/cluster-runs/{d['id']}/stop", headers=ADMIN, json={}, timeout=10)


def test_the_install_line_gets_the_waiting_installations_not_the_approved_list():
    """C8-10: the pretend run's install line is what the install step would let through - the node's waiting
    installations; an approved update nothing waits for is named apart in the plan and installed by no run"""
    cid, n1, n2, ids = file_server_cluster()
    kb = f"KB58{random.randint(10000, 99999)}"
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=HEADERS, timeout=10, json={
        "node_id": n2, "scan": {"status": "succeeded", "source": "wsus", "reboot_pending": False},
        "patches": [{"kb_id": kb, "title": f"2026-12 Cumulative Update ({kb})", "severity": "moderate", "category": "security"}]})
    assert r.status_code == 200, r.text
    run_id = start(cid, ADMIN).json()["id"]
    job = pending(n2)[0]
    assert json.loads(job["commandPayload"])["updates"] == []  # pending, not approved
    answer(job, report(job))
    finish_run(run_id, [n1])
    entry = requests.get(f"{API_URL}/api/v1/patches/catalog", headers=HEADERS, params={"search": kb}, timeout=10).json()
    patch_id = next(p["id"] for p in entry["items"] if p["kb_id"] == kb)
    assert requests.patch(f"{API_URL}/api/v1/patches/catalog/{patch_id}/approve", headers=HEADERS, timeout=10).status_code == 200
    # approved, but nothing waits for n2: not installed by a run - the plan says so
    node = {n["name"]: n for n in plan(cid).json()["order"]}[n2]
    assert node["updates"] == [] and node["approvedNotWaiting"] == [kb] and node["installs"] == []
    second = start(cid, ADMIN)
    assert second.status_code == 200, second.text
    job = pending(n2)[0]
    assert json.loads(job["commandPayload"])["updates"] == []
    answer(job, report(job))
    assert finish_run(second.json()["id"], [n1])["state"] == "finished"
    # an installation waits for n2 (Install updates): now it is on the line, from its job
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=ADMIN, timeout=10, json={
        "name": "Install updates", "targetType": "device", "targetId": ids[n2], "commandType": "patch_install",
        "commandData": {"kb_ids": [kb]}})
    assert r.status_code == 200, r.text
    node = {n["name"]: n for n in plan(cid).json()["order"]}[n2]
    assert node["updates"] == [kb] and node["approvedNotWaiting"] == []
    assert [(i["job"], i["deployment"], i["updates"]) for i in node["installs"]] == [("Install updates", None, [kb])]
    third = start(cid, ADMIN)
    assert third.status_code == 200, third.text
    job = next(j for j in pending(n2) if j["commandType"] == "cluster_pretend")
    assert json.loads(job["commandPayload"])["updates"] == [kb]
    answer(job, report(job))
    assert finish_run(third.json()["id"], [n1])["state"] == "finished"


def test_a_vm_without_role_goes_down_with_the_restart_and_needs_an_ok():
    # R3-1: node b runs VMLOCAL, which is no cluster role: not counted on the others, listed with its stop action
    cid, (a, b, c), _, _ = s2d_cluster([local(8), local(8, [("VM1", 4), ("VMLOCAL", 40)]), local(8)], [("VM1", 1, [1, 0])])
    p = plan(cid).json()
    fits = {f["node"]: f for f in p["capacity"]}
    assert fits[b]["ok"] is True and [m["vm"] for m in fits[b]["moves"]] == ["VM1"], fits[b]
    assert fits[b]["value"].endswith("; not moved (no cluster role), down with the restart: VMLOCAL (stop action: save)")
    assert p["hyperV"] is True and p["localVms"] == [{"node": b, "vm": "VMLOCAL", "stopAction": 3, "stopActionName": "save",
                                                      "mb": 40 * 1024, "affected": False,
                                                      "note": "not affected: the node is not restarted (nothing to install, no restart pending)"}]
    # a pretend run starts; its drain stops with the VM not accepted
    run_id = start(cid, ADMIN).json()["id"]
    d = finish_run(run_id, [n["name"] for n in run(run_id)["plan"]])
    stop = next(w for w in d["wouldStop"] if w["node"] == b)
    assert stop["step"] == "drain" and stop["reason"] == "VM VMLOCAL is no cluster role and is not accepted (stop action: save)"
    # accepted at the start: the drain goes on, the OK is kept with the run and audited
    accept = {"vms": [f"{b}/vmlocal"]}
    run_id = start(cid, ADMIN, accept=accept).json()["id"]
    d = finish_run(run_id, [n["name"] for n in run(run_id)["plan"]])
    assert d["outcome"] == "would_complete", d["wouldStop"]
    assert d["settings"]["accept"] == {"vms": [f"{b}/vmlocal"], "roles": [], "drivers": []}
    node_b = next(n for n in d["nodes"] if n["name"] == b)
    drain = next(s for s in node_b["steps"] if s["step"] == "drain")
    assert [c["id"] for c in drain["checks"]][-2:] == ["capacity", "accepted_vms"]
    assert drain["checks"][-1]["value"] == "VMLOCAL (stop action: save) - accepted"
    text = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/text", headers=HEADERS, timeout=10).text
    assert f"Accepted at the start: VM {b}/vmlocal" in text
    # b is not touched (nothing to install, no restart pending): a changing run does not ask for its VM (C5-3)
    codes = [x["code"] for x in plan_mode(cid, "confirm")["refusals"]]
    assert "non_clustered_vm" not in codes, codes


def test_a_vm_without_role_needs_an_ok_only_on_a_node_that_may_restart():
    # C5-3: a not touched, b restart pending, c not touched but its values 4 h old - each runs a VM that is no role
    old = (datetime.now(timezone.utc) - timedelta(hours=4)).isoformat().replace("+00:00", "Z")
    cid, (a, b, c), _, _ = s2d_cluster([local(64, [("VMA", 4)]), local(64, [("VMB", 4)], restartPending=True),
                                        local(64, [("VMC", 4)], readAt=old)], [])
    p = plan_mode(cid, "confirm")
    vms = {v["vm"]: v["affected"] for v in p["localVms"]}
    assert vms == {"VMA": False, "VMB": True, "VMC": True}, p["localVms"]
    assert {n["name"]: (n["touch"], n["restarts"]) for n in p["order"]} == {
        a: ("untouched", False), b: ("restart_only", True), c: ("untouched", True)}
    asked = sorted(x["vm"] for x in p["refusals"] if x["code"] == "non_clustered_vm")
    assert asked == ["VMB", "VMC"], p["refusals"]


def test_the_order_rule_and_an_admins_fixed_order():
    # b runs 2 VMs, c one, a none and owns the core group: c, b, a
    tag = uuid.uuid4().hex[:6]
    cid = str(uuid.uuid4())
    a, b, c = f"ora{tag}", f"orb{tag}", f"orc{tag}"
    parts = {"nodes": nodes_part([a, b, c]),
             "roles": {"ok": True, "items": roles_part([("V1", b, [b], 111), ("V2", b, [b], 111), ("V3", c, [c], 111)])["items"]
                       + [{"name": "Cluster Group", "type": 1, "isCore": True, "state": 0, "ownerNode": a, "resources": []}]}}
    for n, v in ((a, local(64)), (b, local(64, [("V1", 4), ("V2", 4)])), (c, local(64, [("V3", 4)]))):
        push(n, cid, f"ORCLU-{tag}", "2026-12-17T09:00:00Z", parts, local_values=v)
    p = plan(cid).json()
    assert [n["name"] for n in p["order"]] == [c, b, a], p["order"]
    assert p["order"][0]["reason"] == "1 running VM (4.0 GB) and no other role to move; the least to move first"
    assert "owns the cluster's core group (Cluster Group): last" in p["order"][2]["reason"]
    url = f"{API_URL}/api/v1/clusters/{cid}/run-order"
    # a viewer may not set it; it must name exactly the cluster's nodes
    user_id, headers = viewer()
    try:
        assert requests.put(url, headers=headers, json={"order": [a, b, c]}, timeout=10).status_code == 403
    finally:
        requests.delete(f"{API_URL}/api/v1/users/{user_id}", headers=HEADERS, timeout=10)
    assert requests.put(url, headers=ADMIN, json={"order": [a, b]}, timeout=10).status_code == 422
    assert requests.put(url, headers=ADMIN, json={"order": "x"}, timeout=10).status_code == 422
    r = requests.put(url, headers=ADMIN, json={"order": [a, f"{c}.example.test", b]}, timeout=10)
    assert r.status_code == 200 and r.json()["order"] == [a, f"{c}.example.test", b], r.text
    p = plan(cid).json()
    assert [n["name"] for n in p["order"]] == [a, c, b] and p["order"][0]["reason"].startswith("fixed order (set for this cluster); ")
    audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.order", "limit": 50}, timeout=10)
    assert any(e.get("resource_id") == cid for e in audit.json()["entries"])
    # a node leaves the cluster: the fixed order no longer fits - the rule's order, and a refusal
    push(a, cid, f"ORCLU-{tag}", "2026-12-17T09:10:00Z", {**parts, "nodes": nodes_part([a, b, c, f"ord{tag}"])}, local_values=local(64))
    p = plan(cid).json()
    assert "fixed_order" in [x["code"] for x in p["refusals"]]
    assert requests.put(url, headers=ADMIN, json={"order": None}, timeout=10).json()["order"] is None


def test_an_exchange_dag_is_refused_and_a_run_with_nothing_to_do():
    cid, n1, n2, _ = file_server_cluster()
    parts = {"nodes": nodes_part([n1, n2]), "roles": roles_part([("FS-DATA", n1, [n1, n2], 100)])}
    push(n1, cid, "X", "2026-12-17T09:10:00Z", parts, local_values=local(64, exchange=True, accessPoint=0))
    r = start(cid, ADMIN)
    assert r.status_code == 409 and [x["code"] for x in r.json()["refusals"]] == ["exchange_dag", "no_access_point"]
    assert "StartDagServerMaintenance" in r.json()["refusals"][0]["message"]
    # no Exchange, nothing to install, no restart pending anywhere: a pretend run says a real run does nothing
    push(n1, cid, "X", "2026-12-17T09:11:00Z", parts, local_values=local(64))
    p = plan(cid).json()
    assert p["nothingToDo"] is True and [n["touch"] for n in p["order"]] == ["untouched", "untouched"]
    assert "nothing_to_do" in [x["code"] for x in plan_mode(cid, "confirm")["refusals"]]
    run_id = start(cid, ADMIN).json()["id"]
    for name in (n2, n1):
        job = pending(name)[0]
        body = report(job)
        body["steps"][1]["decision"] = "skip"  # the agent skips the drain of an untouched node
        answer(job, body)
    d = run(run_id)
    assert (d["state"], d["outcome"]) == ("finished", "nothing_to_do"), (d["outcome"], d["reason"])
    assert d["reason"] == "no node has anything to install or a restart pending: a real run would do nothing"


def round5_report(job, hostname):
    """A round 5 agent's report of a node without Hyper-V and nothing to do (its texts as that agent wrote them): the VM
    labels on two checks, the VM count in its log, the moves of the skipped drain and failback"""
    payload = json.loads(job["commandPayload"])
    node = payload["node"]
    skip = "nothing to install and no restart pending: not touched (no drain, no restart)"
    steps = [{"step": "precheck", "action": f"checks only - the node is not touched: 2 checks ok", "command": None, "decision": "would_do",
              "reason": "every check passed", "details": None, "checks": [
                  {"id": "node_memory", "label": "This node's VMs and memory were read (for the capacity check)",
                   "reads": "Msvm_ComputerSystem, Msvm_MemorySettingData, Win32_OperatingSystem",
                   "value": "no Hyper-V: memory not needed for moves", "expected": "read", "ok": True},
                  {"id": "nodes_up", "label": "Every node is Up", "reads": "MSCluster_Node.State", "value": "all Up",
                   "expected": "every node Up", "ok": True}]},
             {"step": "drain", "action": f"would drain {node}: role FS-DATA -> other", "command": f"Suspend-ClusterNode -Name '{node}' -Drain -Wait",
              "decision": "skip", "reason": skip, "details": ["role FS-DATA -> other (preferred owners: a, b) [File Server: failover]"],
              "checks": [{"id": "non_clustered_vms", "label": "Running VMs that are no cluster role (a drain never moves them)",
                          "reads": "Msvm_ComputerSystem (running) without a VM role (MSCluster_ResourceGroup type 111), "
                                   "Msvm_VirtualSystemSettingData.AutomaticShutdownAction",
                          "value": "none", "expected": "none - or each accepted by an admin (they go down with the restart)", "ok": None}]},
             {"step": "failback", "action": f"would move back to {node}", "command": "Move-ClusterGroup", "decision": "skip",
              "reason": skip, "details": [f"role FS-DATA would move back to {node}"], "checks": []}]
    return {"kind": "cluster_run_report", "version": 1, "runId": payload["runId"], "mode": "pretend", "node": node,
            "readAt": "2026-12-19T09:05:00.000Z", "stopStep": None, "stopReason": None, "untouched": True, "steps": steps,
            "readMs": 300, "planMs": 1, "cpuMs": 20, "agentVersion": "0.12.1.116", "error": None,
            "local": local(hyperV=False),
            "log": [f"2026-12-19T09:05:00Z [info] pretend {node}: node values - memory 12595 of 16384 MB free; 0 VM(s): ; "
                    "PowerShell: full language mode; Hyper-V no; build 20348.2849",
                    f"2026-12-19T09:05:00Z [info] pretend {node} precheck: check node_memory = no Hyper-V: memory not needed for "
                    "moves (expected read; reads Msvm_ComputerSystem, Msvm_MemorySettingData, Win32_OperatingSystem) -> ok",
                    f"2026-12-19T09:05:00Z [info] pretend {node} drain: check non_clustered_vms = none (expected none - or each "
                    "accepted by an admin (they go down with the restart); reads Msvm_ComputerSystem (running) ...) -> info"]}


def texts(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from texts(v)
    elif isinstance(value, list):
        for v in value:
            yield from texts(v)


def test_a_cluster_without_hyper_v_names_no_vm_anywhere():
    """C6-4: a file server cluster whose nodes have no Hyper-V (and are VMs on a host cluster): no "VM" in the plan, the
    run page's data, the text, the diagnostics, the list - except the host cluster note. The agents are round 5 agents
    (their VM labels are taken off by the server)."""
    import re
    vm = re.compile(r"\bVMs?\b|virtual machine", re.I)
    cid, n1, n2, _ = file_server_cluster()
    tag = uuid.uuid4().hex[:6]
    hid = str(uuid.uuid4())
    host = f"hvh{tag}"
    host_parts = {"nodes": nodes_part([host, f"hvi{tag}"]), "roles": roles_part([(n1, host, [host], 111), (n2, host, [host], 111)])}
    push(host, hid, f"HVCLU-{tag}", "2026-12-19T09:00:00Z", host_parts, local_values=local(64, [(n1, 8), (n2, 8)]))
    note = f"this cluster's nodes ({', '.join(sorted([n1, n2]))}) are VMs on it"

    def leaks(value):
        # line by line (the diagnostics carry the whole text, the host cluster note one of its lines)
        return [ln for t in texts(value) for ln in t.splitlines() if (vm.search(ln) or "Msvm_" in ln) and not ln.endswith(note)]

    p = plan(cid).json()
    assert p["hyperVState"] == "no" and [r["relation"] for r in p["related"]] == ["host"]
    assert leaks(p) == [], leaks(p)
    run_id = start(cid, ADMIN).json()["id"]
    for name in [n["name"] for n in run(run_id)["plan"]]:
        job = pending(name)[0]
        answer(job, round5_report(job, name))
    detail = run(run_id)
    assert (detail["state"], detail["outcome"]) == ("finished", "nothing_to_do"), detail["reason"]
    assert detail["nodes"][0]["report"]["result"] == "not_touched"
    assert leaks(detail) == [], leaks(detail)
    text = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/text", headers=HEADERS, timeout=10).text
    assert [ln for ln in text.splitlines() if vm.search(ln) or "Msvm_" in ln] == [f"  host cluster HVCLU-{tag}: {note}"]
    assert "nothing moves: the node is not touched" in text and "would move back" not in text
    diag = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/diagnostics", headers=HEADERS, timeout=10).json()
    assert leaks(diag) == [], leaks(diag)
    assert any("MB free; PowerShell: full language mode; Hyper-V no;" in line for a in diag["agentLogs"] for line in a["lines"])
    timeline = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/timeline", headers=HEADERS, params={"limit": 500}, timeout=10).json()
    assert leaks(timeline) == [], leaks(timeline)
    runs = requests.get(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, timeout=10).json()
    assert leaks(runs) == []
    # C6-3: the untouched node's moves only under "If this node were touched"
    drain = next(s for s in detail["nodes"][0]["steps"] if s["step"] == "drain")
    assert drain["details"] is None and drain["checks"] is None and drain["ifTouched"]["details"][0].startswith("role FS-DATA")


def codes(node) -> set:
    """Every code in a run text node (C7-1)"""
    if isinstance(node, dict):
        return ({node["c"]} if "c" in node else set()) | {c for v in (node.get("a") or {}).values() for c in codes(v)} \
            | {c for v in node.get("i") or [] for c in codes(v)}
    return set()


def test_c7_1_the_run_texts_are_stored_and_served_with_their_codes():
    """The run's reason, the plan's reasons, a would-stop and the drain the server stopped, the server's capacity check
    and every event of the timeline: each comes with its code (the run page renders it in the reader's language)"""
    cid, (a, b, c), _, _ = s2d_cluster([local(40), local(64, [("VMBIG", 48)]), local(20)], [("VMBIG", 1, [1, 0])])
    p = plan(cid).json()
    assert all(n["t"]["reason"]["c"] in ("plan.reason_least", "plan.reason_core") for n in p["order"]), p["order"]
    fit_b = next(f for f in p["capacity"] if f["node"] == b)
    assert fit_b["t"]["value"]["c"] == "cap.node" and codes(fit_b["t"]["value"]) >= {"cap.misfit", "cap.keeps", "cap.counted"}
    run_id = start(cid, ADMIN).json()["id"]
    d = finish_run(run_id, [n["name"] for n in run(run_id)["plan"]])
    assert d["outcome"] == "would_stop" and d["t"]["reason"]["c"] == "finish.would_stop", d.get("t")
    assert "step.drain" in codes(d["t"]["reason"])
    assert all(n["t"]["reason"]["c"].startswith("plan.reason_") for n in d["plan"]), d["plan"]
    stop = next(w for w in d["wouldStop"] if w["node"] == b)
    assert stop["t"]["reason"]["c"] == "cap.not_fit", stop
    node_b = next(n for n in d["nodes"] if n["name"] == b)
    drain = next(s for s in node_b["steps"] if s["step"] == "drain")
    assert drain["t"]["reason"]["c"] == "cap.not_fit" and drain["checks"][-1]["t"]["label"]["c"] == "check.capacity.label"
    assert node_b["report"]["t"]["message"]["c"] == "event.report"
    r = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/timeline?limit=100", headers=ADMIN, timeout=10)
    assert r.status_code == 200, r.text
    events = r.json()["events"]
    by_kind = {e["kind"]: e for e in events}
    assert by_kind["start"]["t"]["message"]["c"] == "event.start"
    assert by_kind["dispatch"]["t"]["message"]["c"] == "event.dispatch"
    assert by_kind["finish"]["t"]["message"] == d["t"]["reason"]
    # the agent's own steps of this fake report carry no codes (an agent of round 6): English only, never a guessed code
    precheck = next(s for s in node_b["steps"] if s["step"] == "precheck")
    assert "action" not in (precheck.get("t") or {})
    # the English stays the stored text (old pages, the API, the text export)
    assert d["reason"].startswith("a real run would stop at ") and stop["reason"].startswith("the VMs do not fit: ")
