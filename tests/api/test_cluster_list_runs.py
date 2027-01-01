"""The cluster list shows each cluster's run (GET /api/v1/clusters: `run`, `kill`): what it waits for, a kill switch, the last
real run that failed or was stopped, active runs first - for whoever may read runs, and nobody else."""
import uuid

import requests

from test_cluster_run_confirm import (AU7, API_URL, HEADERS, answer, approved_kb, cluster, confirm, one, preview, run, stage, start,  # noqa: F401
                                      step_result, update_job, windows)
from test_cluster_runs import report


def listed(cid, headers=HEADERS):
    """The cluster's entry in the list, found by its name"""
    name = requests.get(f"{API_URL}/api/v1/clusters/{cid}", headers=HEADERS, timeout=10).json()["name"]
    r = requests.get(f"{API_URL}/api/v1/clusters", headers=headers, params={"search": name}, timeout=10)
    assert r.status_code == 200, r.text
    return next(c for c in r.json()["clusters"] if c["id"] == cid)


def stop(run_id):
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, json={"reason": "test end"}, timeout=10)


def test_what_the_list_says_of_a_confirmed_run_from_its_click_to_its_end(cluster):  # noqa: F811
    cid, first, _, _ = cluster()
    assert listed(cid)["run"] is None and listed(cid)["kill"] is None
    run_id = start(cid).json()["id"]
    seen = listed(cid)["run"]
    assert (seen["id"], seen["status"], seen["phase"], seen["node"], seen["position"], seen["nodes"]) == (run_id, "running", "preview", first, 1, 2)
    job = one(first, "cluster_pretend")
    answer(job, preview(job))
    seen = listed(cid)["run"]
    assert (seen["status"], seen["phase"], seen["step"]) == ("waiting_for_you", "confirm", "drain") and seen["since"], seen
    assert confirm(run_id, "drain", 1).status_code == 200
    assert (listed(cid)["run"]["status"], listed(cid)["run"]["phase"]) == ("running", "execute")
    # the kill switch: on hold; off again, it waits for the person who lets it go on
    switch = f"{API_URL}/api/v1/clusters/{cid}/kill-switch"
    try:
        assert requests.put(switch, headers=HEADERS, json={"on": True, "reason": "alarm"}, timeout=10).status_code == 200
        entry = listed(cid)
        assert (entry["run"]["status"], entry["kill"]["scope"]) == ("on_hold", "cluster") and entry["kill"]["by"], entry
    finally:
        requests.put(switch, headers=HEADERS, json={"on": False}, timeout=10)
    assert listed(cid)["kill"] is None
    stop(run_id)
    if run(run_id)["state"] != "stopped":  # its running step is finished first
        step = one(first, "cluster_step")
        answer(step, step_result(step))
    seen = listed(cid)["run"]
    assert (seen["id"], seen["status"]) == (run_id, "stopped") and seen["finishedAt"], seen


def test_a_staged_run_that_waits_for_the_ok_says_since_when(cluster):  # noqa: F811
    cid, first, second, ids = cluster(**AU7)
    updates = update_job(ids[first], [approved_kb(first)])
    started = start(cid, staged=True)
    assert started.status_code == 200, started.text
    run_id = started.json()["id"]
    try:
        stage(run_id, first, 1, updates)
        stage(run_id, second, 2, None, pending=False)
        seen = listed(cid)["run"]
        assert (seen["status"], seen["phase"], seen["settings"]) == ("waiting_for_you", "restart_ok", {"when": "window", "staged": True}), seen
        assert seen["since"] == run(run_id)["restartWait"]["since"]
    finally:
        stop(run_id)


def test_active_runs_come_first(cluster):  # noqa: F811
    cid, _, _, _ = cluster()
    run_id = start(cid).json()["id"]
    try:
        r = requests.get(f"{API_URL}/api/v1/clusters", headers=HEADERS, params={"limit": 500}, timeout=20).json()["clusters"]
        active = [bool(c["run"]) and c["run"]["status"] not in ("failed", "stopped") for c in r]
        assert any(active) and active == sorted(active, reverse=True), active
    finally:
        stop(run_id)


def test_who_may_not_read_runs_gets_none_through_the_list(cluster):  # noqa: F811
    cid, _, _, _ = cluster()
    run_id = start(cid).json()["id"]
    name, password = f"crun-none-{uuid.uuid4().hex[:8]}", f"Crun-{uuid.uuid4().hex[:10]}9!"
    r = requests.post(f"{API_URL}/api/v1/users", headers=HEADERS, json={"username": name, "password": password}, timeout=10)
    assert r.status_code in (200, 201), r.text
    try:
        login = requests.post(f"{API_URL}/api/v1/auth/login", json={"username": name, "password": password}, timeout=10)
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        for path in (f"cluster-runs/{run_id}", f"clusters/{cid}/runs", "clusters"):
            answered = requests.get(f"{API_URL}/api/v1/{path}", headers=headers, timeout=10)
            assert answered.status_code == 403 and run_id not in answered.text, (path, answered.text)
    finally:
        requests.delete(f"{API_URL}/api/v1/users/{r.json()['id']}", headers=HEADERS, timeout=10)
        stop(run_id)


def test_a_staged_pretend_run_lists_the_installation_first_per_node(cluster):  # noqa: F811
    cid, first, second, _ = cluster(**AU7)
    for staged, order in ((True, ["precheck", "stage_install", "drain", "restart"]), (False, ["precheck", "drain", "install", "restart"])):
        r = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, json={"mode": "pretend", "staged": staged}, timeout=10)
        assert r.status_code == 200, r.text
        for host in (first, second):
            job = one(host, "cluster_pretend")
            body = report(job)
            check = {"id": "updates", "label": "Updates", "reads": "the server", "value": "none", "expected": "-", "ok": None}
            body["steps"] += [{"step": s, "action": f"would {s}", "command": None, "checks": [{**check, "id": s}], "decision": "would_do",
                               "reason": "r", "details": None} for s in ("install", "restart")]
            answer(job, body)
        for node in run(r.json()["id"])["nodes"]:
            assert [s["step"] for s in node["steps"]] == order, node
            assert [c["id"] for s in node["steps"] for c in s["checks"] if c["id"] in ("install", "restart")] == ["install", "restart"]
