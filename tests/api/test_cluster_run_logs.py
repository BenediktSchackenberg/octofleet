"""C8-18: the cluster logs of a confirmed run that failed - queued for the affected node's agent when it knows the job
(`logsVersion` in its cluster report), never for an older agent; the agent's zip through its result route; the run page's
state (any reader); the download (`clusters:run`: a viewer gets 403 - before any 404 or 409 - and every download is
audited with who, the run and the file). The agents are simulated through the agent API (invented names)."""
import base64
import hashlib
import io
import json
import uuid
import zipfile

import requests
from test_cluster_run_confirm import (  # noqa: F401 - the windows fixture
    AGENT,
    API_URL,
    HEADERS,
    WINDOWS,
    answer,
    jobs,
    local,
    one,
    preview,
    run,
    start,
    windows,
)
from test_cluster_runs import viewer


def push(hostname, cid, name, parts, logs_version):
    cluster = {"member": True, "state": "member", "name": name, "nodes": [], "s2d": False, "error": None, "runVersion": 9,
               "inventory": {"id": cid, "idSource": "wmi", "name": name, "s2d": False, "readAt": "2026-12-17T09:00:00Z", "parts": parts},
               "local": local()}
    if logs_version is not None:
        cluster["logsVersion"] = logs_version
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "system": {"os": WINDOWS, "cluster": cluster}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def failed_run(windows, logs_version=1):
    """A 2-node file server cluster whose run fails at the check before node 1's drain: (run id, node 1, node 2)"""
    tag = uuid.uuid4().hex[:6]
    cid = str(uuid.uuid4())
    n1, n2 = f"cla{tag}", f"clb{tag}"
    parts = {"nodes": {"ok": True, "items": [{"name": n, "state": 0, "stateName": "Up"} for n in (n1, n2)]},
             "roles": {"ok": True, "items": [{"name": "Cluster Group", "type": 1, "isCore": True, "state": 0, "stateName": "Online",
                                              "ownerNode": n2, "preferredOwners": [], "resources": []}]}}
    for n in (n1, n2):
        windows(push(n, cid, f"LOGCLU-{tag}", parts, logs_version))
    r = start(cid)
    assert r.status_code == 200, r.text
    run_id = r.json()["id"]
    first = run(run_id)["plan"][0]["name"]
    job = one(first, "cluster_pretend")
    answer(job, preview(job, "would_stop", "node X is Paused"))
    assert (run(run_id)["state"], run(run_id)["outcome"]) == ("failed", "failed")
    return run_id, first, n2 if first == n1 else n1


def logs_state(run_id, headers=HEADERS):
    r = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/logs", headers=headers, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def download(run_id, headers=HEADERS):
    return requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/logs/download", headers=headers, timeout=30)


def zipped() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps({"kind": "cluster_logs_manifest"}))
        z.writestr("NODE1_cluster.log", "00000000.00000000::2026/12/19-21:21:00.000 INFO  [RCM] test\n" * 200)
    return buf.getvalue()


def test_queued_on_the_failure_stored_and_downloaded_with_an_audit(windows):
    run_id, first, core = failed_run(windows)
    job = one(first, "cluster_logs")
    payload = json.loads(job["commandPayload"])
    assert (payload["affected"], payload["coreOwner"], payload["nodes"]) == (first, core, [first])
    # the core group's owner collects its own: a node may not read another one's log
    assert json.loads(one(core, "cluster_logs")["commandPayload"])["nodes"] == [core]
    state = logs_state(run_id)
    assert (state["state"], state["collector"], state["affected"]) == ("collecting", first, first)
    assert [(o["node"], o["state"]) for o in state["others"]] == [(core, "collecting")]
    user_id, viewer_headers = viewer()
    try:
        # any reader sees the state; only clusters:run downloads - a viewer gets 403 before the 409 an admin gets now
        assert logs_state(run_id, viewer_headers)["state"] == "collecting"
        assert download(run_id, viewer_headers).status_code == 403
        r = download(run_id)
        assert r.status_code == 409 and r.json()["state"] == "collecting", r.text
        # the agent: its start, then the result with the zip
        raw = zipped()
        iid = job["instanceId"]
        assert requests.post(f"{API_URL}/api/v1/jobs/instances/{iid}/start", headers=AGENT, timeout=10).status_code == 200
        r = requests.post(f"{API_URL}/api/v1/jobs/instances/{iid}/result", headers=AGENT, timeout=30, json={
            "success": True, "exitCode": 0, "stdout": json.dumps({"kind": "cluster_logs_manifest", "truncated": False, "parts": []}),
            "stderr": "", "bundle": {"name": "logs.zip", "base64": base64.b64encode(raw).decode(), "sha256": hashlib.sha256(raw).hexdigest()}})
        assert r.status_code == 200, r.text
        state = logs_state(run_id)
        assert (state["state"], state["sizeBytes"], state["sha256"]) == ("ready", len(raw), hashlib.sha256(raw).hexdigest())
        assert download(run_id, viewer_headers).status_code == 403
        r = download(run_id)
        assert r.status_code == 200 and r.content == raw and r.headers["content-type"] == "application/zip"
        assert state["fileName"] in r.headers["content-disposition"]
        audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.logs_download", "limit": 200},
                             timeout=10)
        assert audit.status_code == 200, audit.text
        mine = [e["details"] for e in audit.json()["entries"] if e.get("resource_id") == run_id]
        assert len(mine) == 1 and mine[0]["file"] == state["fileName"] and mine[0]["sizeBytes"] == len(raw), mine
        # the run itself did not change
        assert (run(run_id)["state"], run(run_id)["outcome"]) == ("failed", "failed")
    finally:
        requests.delete(f"{API_URL}/api/v1/users/{user_id}", headers=HEADERS, timeout=10)


def test_an_older_agent_is_never_sent_the_job_and_unknown_runs(windows):
    run_id, first, other = failed_run(windows, logs_version=None)
    # an agent without logsVersion would run an unknown job type as a script: nothing is sent
    assert jobs(first) == [] and jobs(other) == []
    state = logs_state(run_id)
    assert (state["state"], state["reasonCode"]) == ("skipped", "no_node"), state
    assert [p["why"] for p in state["detail"]["passed"]] == ["agent_too_old", "agent_too_old"]
    assert download(run_id).status_code == 409
    # unknown run: 404 for the reader and the admin, 403 for a viewer's download (authorize first)
    unknown = str(uuid.uuid4())
    assert requests.get(f"{API_URL}/api/v1/cluster-runs/{unknown}/logs", headers=HEADERS, timeout=10).status_code == 404
    assert download(unknown).status_code == 404
    user_id, viewer_headers = viewer()
    try:
        assert download(unknown, viewer_headers).status_code == 403
        assert download(run_id, viewer_headers).status_code == 403
    finally:
        requests.delete(f"{API_URL}/api/v1/users/{user_id}", headers=HEADERS, timeout=10)


def test_a_finished_or_pretend_run_has_none():
    """A pretend run that was stopped: no collection (state none, not wanted)"""
    tag = uuid.uuid4().hex[:6]
    cid = str(uuid.uuid4())
    parts = {"nodes": {"ok": True, "items": [{"name": n, "state": 0, "stateName": "Up"} for n in (f"cpa{tag}", f"cpb{tag}")]},
             "roles": {"ok": True, "items": []}}
    for n in (f"cpa{tag}", f"cpb{tag}"):
        push(n, cid, f"PCLU-{tag}", parts, 1)
    r = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, timeout=15, json={"mode": "pretend"})
    assert r.status_code == 200, r.text
    run_id = r.json()["id"]
    assert requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10, json={}).status_code == 200
    assert run(run_id)["state"] == "stopped"
    assert logs_state(run_id) == {"state": "none", "wanted": False}
    assert [j for n in (f"cpa{tag}", f"cpb{tag}") for j in jobs(n) if j["commandType"] == "cluster_logs"] == []
