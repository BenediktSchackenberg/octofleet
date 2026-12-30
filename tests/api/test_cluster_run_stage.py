"""Staged runs through the API: every node installs at the same time after one click (or as many as the setting says), the
restarts stay one node after another."""
import uuid

import pytest
import requests

from test_cluster_run_confirm import (AGENT, AU7, API_URL, HEADERS, answer, approved_kb, checked, cluster, confirm, installs, jobs,  # noqa: F401
                                      one, preview, push, ready, released, restart_ok, run, stage, start, step_result, timeline, update_job,
                                      windows, wu_result)


def call(method, path, headers=HEADERS, **body):
    return requests.request(method, f"{API_URL}/api/v1/{path}", headers=headers, timeout=15, **({"json": body} if body else {}))


def given(host):
    """What the run gave this node, without the cluster read that the server asks of an idle node now and then"""
    return [j for j in jobs(host) if j["commandType"] != "inventory"]


def stop(run_id):
    call("POST", f"cluster-runs/{run_id}/stop", reason="test end")


@pytest.fixture
def many(windows):  # noqa: F811
    """make(n) -> (cluster id, [(host, waiting update job)] in the run's order): n nodes, one update waits on each"""
    def make(count):
        tag, cid = uuid.uuid4().hex[:6], str(uuid.uuid4())
        hosts = [f"cs{i:02d}{tag}" for i in range(1, count + 1)]
        parts = {"nodes": {"ok": True, "items": [{"name": n, "state": 0, "stateName": "Up"} for n in hosts]}, "roles": {"ok": True, "items": []}}
        ids = {n: push(n, cid, f"STG-{tag}", parts, 9, **AU7) for n in hosts}
        for node_uuid in ids.values():
            windows(node_uuid)
        return cid, [(n, update_job(ids[n], [approved_kb(n)])) for n in hosts]
    return make


@pytest.mark.parametrize("count", [3, 16])
def test_every_node_gets_its_installation_after_one_click_and_one_node_restarts_at_a_time(many, count):
    cid, waiting = many(count)
    r = start(cid, staged=True)
    assert r.status_code == 200, r.text
    run_id = r.json()["id"]
    try:
        assert [n["name"] for n in r.json().get("plan") or run(run_id)["plan"]] == [h for h, _ in waiting]
        nodes = [installs(h, j) for h, j in waiting]
        handed = released(run_id, *nodes)  # taken by every agent before one of them answered
        assert len(handed) == count
        seen = run(run_id)
        assert {n["status"]["code"] for n in seen["nodes"]} == {"working"} and {n["state"] for n in seen["stage"]["nodes"]} == {"installing"}
        assert f"0 of {count} nodes installed" in requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/text", headers=HEADERS, timeout=10).text
        for job in reversed(handed):
            wu_result(job)
        checked(*nodes)
        seen = run(run_id)
        assert (seen["phase"], seen["restartWait"]["nodes"], seen["progress"]["done"]) == ("restart_ok", [h for h, _ in waiting], count), seen["reason"]
        assert [e["kind"] for e in timeline(run_id)].count("confirm") == 1
        # after the OK: a drain is offered for the first node only, the others get nothing
        assert restart_ok(run_id).status_code == 200
        for host, _ in waiting:
            ready(host)
        ready(waiting[0][0])
        assert confirm(run_id, "drain", 1).status_code == 200
        assert [h for h, _ in waiting if jobs(h, "cluster_step")] == [waiting[0][0]]
        assert confirm(run_id, "drain", 2).status_code == 409
    finally:
        stop(run_id)


def test_with_a_number_the_next_node_waits_for_its_turn(many):
    cid, waiting = many(3)
    assert call("PUT", f"clusters/{cid}/stage-limit", limit=1).json()["stageLimit"] == {"limit": 1, "cluster": 1, "global": 0}
    run_id = start(cid, staged=True).json()["id"]
    try:
        first, second, third = [h for h, _ in waiting]
        check = one(first, "cluster_pretend")
        answer(check, preview(check))
        assert confirm(run_id, "stage_install_all", 1).status_code == 200
        job = one(first, waiting[0][1])
        assert given(second) == [] and given(third) == []
        assert call("PUT", f"clusters/{cid}/stage-limit", limit=0).status_code == 200  # a run keeps what it started with
        wu_result(job)
        check = one(second, "cluster_pretend")  # the cluster is read before the next one
        assert jobs(second, waiting[1][1]) == []
        answer(check, preview(check))
        assert one(second, waiting[1][1]) and given(third) == []
    finally:
        stop(run_id)


def test_the_setting_is_checked_audited_and_needs_the_permission(cluster):  # noqa: F811
    cid, _, _, _ = cluster()
    path = f"clusters/{cid}/stage-limit"
    for bad in (-1, 65, True, "2", 1.5):
        assert call("PUT", path, limit=bad).status_code == 422, bad
    assert call("PUT", path, other=1).status_code == 422
    assert call("PUT", path, headers=AGENT, limit=1).status_code in (401, 403)
    assert call("PUT", f"clusters/{uuid.uuid4()}/stage-limit", limit=1).status_code == 404
    assert call("PUT", path, limit=2).status_code == 200
    assert call("GET", f"clusters/{cid}/run-settings").json()["stageLimit"]["limit"] == 2
    plan = call("GET", f"clusters/{cid}/run-plan?mode=confirm&staged=true").json()
    assert plan["stage"]["limit"] == 2 and call("GET", f"clusters/{cid}/run-plan?mode=confirm").json()["stage"] is None
    r = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.stage_limit", "limit": 100}, timeout=10)
    (entry,) = [e for e in r.json()["entries"] if e.get("resource_id") == cid]
    assert (entry["details"]["before"], entry["details"]["after"]) == (None, 2) and entry["details"]["by"]
    assert call("PUT", path, limit=None).json()["stageLimit"]["cluster"] is None
    assert call("PUT", "settings/cluster-runs", stageLimit=65).status_code == 422


def test_a_node_that_fails_is_named_and_no_node_restarts(many):
    cid, waiting = many(3)
    run_id = start(cid, staged=True).json()["id"]
    handed = released(run_id, *[installs(h, j) for h, j in waiting])
    answer(handed[1], {"kind": "x"}, success=False)
    assert run(run_id)["state"] == "running"  # the others go on to their end
    wu_result(handed[0])
    wu_result(handed[2])
    r = run(run_id)
    assert (r["state"], r["failedNodes"], r["stopDetail"]["node"]) == ("failed", 1, waiting[1][0]), r
    assert waiting[1][0] in r["reason"] and [n["status"]["code"] for n in r["nodes"]] == ["staged", "failed", "staged"]
    assert [jobs(h, "cluster_step") for h, _ in waiting] == [[]] * 3
