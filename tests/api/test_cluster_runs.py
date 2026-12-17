"""Cluster runs, pretend mode (cluster_run.py): the plan with its order and reasons, refusals (Windows CAU configured, a
node paused, an agent that does not know runs), permissions (a viewer can read but never start or stop, and gets 403
before any 409), one node at a time, the node reports, the end (would_stop / would_complete), the run page, the text, the
paged timeline, the diagnostics, the stop, a failed node, one run per cluster, and that the job type is server-only.
The agents are simulated through the agent API with fake reports (invented names)."""
import json
import os
import threading
import uuid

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


def push(hostname, cid, name, read_at, parts, run_version=1, s2d=False):
    cluster = {"member": True, "state": "member", "name": name, "nodes": [], "s2d": s2d, "error": None,
               "inventory": {"id": cid, "idSource": "wmi", "name": name, "s2d": s2d, "readAt": read_at, "parts": parts}}
    if run_version is not None:
        cluster["runVersion"] = run_version
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "system": {"os": WINDOWS, "cluster": cluster}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def file_server_cluster(roles=None, paused=(), run_version=1, extra_roles=()):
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


def start(cid, headers=HEADERS, mode="pretend"):
    return requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=headers, json={"mode": mode, "note": "compare with scripts"}, timeout=15)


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
    # the preferred owner (node 1) goes last
    assert [n["name"] for n in p["order"]] == [n2, n1]
    assert p["order"][1]["preferredOf"] == ["FS-DATA"] and "first preferred owner of 1 role(s) (FS-DATA)" in p["order"][1]["reason"]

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
    # a second run of the same cluster is refused while this one is active
    again = start(cid, ADMIN)
    assert again.status_code == 409 and again.json()["refusals"][0]["code"] == "run_active"

    answer(first[0], report(first[0]))
    second = pending(n1)
    assert len(second) == 1 and json.loads(second[0]["commandPayload"])["last"] is True
    answer(second[0], report(second[0], stop_step="precheck"))

    detail = run(run_id)
    assert (detail["state"], detail["outcome"]) == ("finished", "would_stop")
    assert detail["reason"] == f"a real run would stop at {n1} (precheck)"
    assert detail["wouldStop"] == [{"node": n1, "position": 2, "step": "precheck", "reason": "a node is paused"}]
    assert [n["name"] for n in detail["nodes"]] == [n2, n1]
    node = detail["nodes"][0]
    assert node["report"]["result"] == "would_complete" and node["report"]["detail"]["readMs"] == 640
    assert "log" not in node["report"]["detail"]  # the log excerpt is in the diagnostics, not on the page
    assert [s["step"] for s in node["steps"]] == ["precheck", "drain"]
    assert node["steps"][0]["checks"][0]["value"] == "all Up" and node["steps"][1]["details"] == ["role FS-DATA would move"]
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
    assert body["versions"] == {"agents": {n2: "0.12.2.0", n1: "0.12.2.0"}, "runProtocol": 1}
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
    # only pretend runs in this version; an unknown cluster is 404
    assert start(cid, ADMIN, mode="auto").status_code == 409
    assert start(str(uuid.uuid4()), ADMIN).status_code == 404


def test_stop_before_the_node_picked_up_its_job_and_a_failed_node():
    cid, n1, n2, _ = file_server_cluster()
    run_id = start(cid, ADMIN).json()["id"]
    r = requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=ADMIN, json={"reason": "window over"}, timeout=10)
    assert r.status_code == 200 and r.json()["outcome"] == "stopped"
    d = run(run_id)
    assert (d["state"], d["outcome"], d["stopRequestedBy"]) == ("stopped", "stopped", "admin")
    assert d["reason"] == f"stopped by admin before {n2} was evaluated: window over"
    assert pending(n2) == []  # the job was cancelled before an agent took it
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
