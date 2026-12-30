"""The status of every node of a cluster run: the same on GET /cluster-runs/{id} and GET /clusters/{id}/run-nodes, in the text and
the diagnostics - through both parts of a staged run, after a failed step, and never for a pretend run."""
import uuid

import requests

from test_cluster_run_confirm import (AU7, API_URL, HEADERS, answer, approved_kb, checked, cluster, confirm, installs, one, preview, ready, restart_ok,  # noqa: F401
                                      run, wu_result, released, start, step_result, update_job, windows)


def stop(run_id):
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, json={"reason": "test end"}, timeout=10)


def get(path, headers=HEADERS):
    r = requests.get(f"{API_URL}/api/v1/{path}", headers=headers, timeout=10)
    assert r.status_code == 200, (path, r.text)
    return r


def look(cid, run_id):
    """(statuses, progress): what every place says of the run's nodes"""
    seen, page = run(run_id), get(f"clusters/{cid}/run-nodes").json()
    assert page["run"]["id"] == run_id
    statuses = [n["status"] for n in seen["nodes"]]
    assert [n["status"] for n in page["nodes"]] == statuses and page["progress"] == seen["progress"]
    diagnostics = get(f"cluster-runs/{run_id}/diagnostics").json()
    assert [n["status"] for n in diagnostics["run"]["nodes"]] == statuses
    lines = get(f"cluster-runs/{run_id}/text").text
    assert "Status of the nodes: " in lines and "Status of the nodes: " in diagnostics["text"]
    return statuses, seen["progress"]


def test_a_staged_run_says_installed_first_and_done_only_after_the_restart(cluster):  # noqa: F811
    cid, first, second, ids = cluster(**AU7)
    kb = approved_kb(first)
    updates = update_job(ids[first], [kb])
    run_id = start(cid, staged=True).json()["id"]
    try:
        found, progress = look(cid, run_id)
        assert [(s["code"], s.get("phase")) for s in found] == [("working", "preview"), ("waiting", None)]
        (job,) = released(run_id, installs(first, updates), installs(second))
        found, progress = look(cid, run_id)
        assert [(s["code"], s.get("step")) for s in found] == [("working", "install"), ("waiting", None)] and found[0]["since"]
        wu_result(job)
        found, progress = look(cid, run_id)
        assert (found[0]["code"], found[0]["updates"], found[1]["code"], found[1]["nothingInstalled"]) == ("staged", [kb], "waiting", True), found
        assert found[0]["endedAt"] and found[0]["seconds"] is not None
        assert f"  1. {first}: Updates installed, restart pending (1 update, ended " in get(f"cluster-runs/{run_id}/text").text
        checked(installs(first), installs(second, pending=False))
        found, progress = look(cid, run_id)
        assert [s["code"] for s in found] == ["staged", "waiting"] and found[1]["nothingInstalled"] is True
        assert progress == {"part": "install", "count": 2, "done": 1, "nothing": 1, "failed": 0}
        assert restart_ok(run_id).status_code == 200
        ready(first)
        ready(second, pending=False)
        ready(first)
        found, progress = look(cid, run_id)
        assert (found[0]["code"], found[0]["step"], found[0]["updates"]) == ("waiting_for_you", "drain", [kb])
        assert (progress["part"], progress["done"]) == ("restart", 0)
        assert confirm(run_id, "drain", 1).status_code == 200
        assert [s["code"] for s in look(cid, run_id)[0]] == ["working", "waiting"]
    finally:
        stop(run_id)


def test_a_failed_step_names_the_step_and_the_reason(cluster):  # noqa: F811
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    job = one(first, "cluster_pretend")
    answer(job, preview(job))
    assert confirm(run_id, "drain", 1).status_code == 200
    job = one(first, "cluster_step")
    answer(job, step_result(job, "failed", "a role did not move"))
    found, progress = look(cid, run_id)
    assert (found[0]["code"], found[0]["step"], found[0]["reason"], found[1]["code"]) == ("failed", "drain", "a role did not move", "not_reached")
    assert progress["failed"] == 1
    assert ": Failed: Drain (ended " in get(f"cluster-runs/{run_id}/text").text


def test_a_pretend_run_is_never_the_clusters_run(cluster):  # noqa: F811
    cid, _, _, _ = cluster()
    empty = {"run": None, "progress": None, "nodes": []}
    assert get(f"clusters/{cid}/run-nodes").json() == empty
    real = start(cid).json()["id"]
    stop(real)
    pretend = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, json={"mode": "pretend"}, timeout=10).json()["id"]
    try:
        seen = run(pretend)
        assert seen["progress"] is None and [n["status"] for n in seen["nodes"]] == [None, None]
        assert get(f"clusters/{cid}/run-nodes").json()["run"]["id"] == real
        assert get(f"cluster-runs/{pretend}/diagnostics").json()["run"]["progress"] is None
    finally:
        stop(pretend)


def test_an_unknown_cluster_and_a_user_who_may_not_read_runs(cluster):  # noqa: F811
    url = f"{API_URL}/api/v1/clusters"
    for unknown in (uuid.uuid4(), "nonsense"):
        assert requests.get(f"{url}/{unknown}/run-nodes", headers=HEADERS, timeout=10).status_code == 404
    cid, _, _, _ = cluster()
    assert requests.get(f"{url}/{cid}/run-nodes", timeout=10).status_code in (401, 403)
    name, password = f"crun-none-{uuid.uuid4().hex[:8]}", f"Crun-{uuid.uuid4().hex[:10]}9!"
    user = requests.post(f"{API_URL}/api/v1/users", headers=HEADERS, json={"username": name, "password": password}, timeout=10)
    assert user.status_code in (200, 201), user.text
    try:
        login = requests.post(f"{API_URL}/api/v1/auth/login", json={"username": name, "password": password}, timeout=10)
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        assert requests.get(f"{url}/{cid}/run-nodes", headers=headers, timeout=10).status_code == 403
    finally:
        requests.delete(f"{API_URL}/api/v1/users/{user.json()['id']}", headers=HEADERS, timeout=10)
