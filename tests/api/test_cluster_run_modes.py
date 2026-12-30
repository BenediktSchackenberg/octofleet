"""The modes of a cluster run through the API: now instead of in the maintenance window, the kill switch that holds a run,
and staged runs that wait for a person's OK before their restarts."""
import requests

from test_cluster_run_confirm import (AGENT, API_URL, HEADERS, answer, approved_kb, cluster, codes, confirm, jobs, one, preview, run,  # noqa: F401
                                      start, step_result, timeline, to_install, update_job, windows, wu_result)

WHY = "ad hoc: the storage vendor waits"


def refusal_codes(r):
    return {x["code"] for x in r.json()["refusals"]}


def audit(action, resource_id):
    r = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": action, "limit": 100}, timeout=10)
    assert r.status_code == 200, r.text
    return [e for e in r.json()["entries"] if e.get("resource_id") == resource_id]


def stop(run_id):
    requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, json={"reason": "test end"}, timeout=10)


def test_an_ad_hoc_run_starts_outside_the_window_with_a_reason_and_says_so(cluster):  # noqa: F811
    cid, first, _, ids = cluster(open_now=False)
    assert refusal_codes(start(cid)) == {"window_closed"}
    refused = start(cid, when="now")
    assert refused.status_code == 409 and "whenReason" in refused.json()["refusals"][0]["message"]
    assert refusal_codes(start(cid, when="tomorrow")) == {"settings"}
    plan = {w: requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-plan", headers=HEADERS, params={"mode": "confirm", "when": w},
                            timeout=10).json() for w in ("window", "now")}
    assert (plan["window"]["canStart"], plan["now"]["canStart"]) == (False, True), plan["now"]["refusals"]
    update = update_job(ids[first], [approved_kb(first)])
    r = start(cid, when="now", whenReason=WHY)
    assert r.status_code == 200, r.text
    run_id = r.json()["id"]
    try:
        seen = run(run_id)
        assert (seen["settings"]["when"], seen["settings"]["whenReason"]) == ("now", WHY)
        first_event = timeline(run_id)[0]
        assert first_event["kind"] == "start" and WHY in first_event["message"] and first_event["t"]["message"]["c"] == "event.start_now"
        entry = audit("cluster_run.start", run_id)[0]["details"]
        assert (entry["when"], entry["whenReason"]) == ("now", WHY), entry
        text = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/text", headers=HEADERS, timeout=10).text
        assert f"When: now, outside the maintenance window - {WHY}" in text
        history = requests.get(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, timeout=10).json()["runs"]
        assert history[0]["settings"]["when"] == "now"
        # the installation itself goes through the gate without a window
        to_install(run_id, first)
        wu_result(one(first, update))
        assert run(run_id)["currentStep"] == "restart"
    finally:
        stop(run_id)


def post(run_id, what, headers=HEADERS):
    return requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/{what}", headers=headers, json={}, timeout=10)


def cluster_kill(cid, on, reason=None):
    r = requests.put(f"{API_URL}/api/v1/clusters/{cid}/kill-switch", headers=HEADERS, json={"on": on, "reason": reason}, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_cluster_kill_switch_holds_the_run_until_someone_lets_it_go_on(cluster):  # noqa: F811
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    job = one(first, "cluster_pretend")
    answer(job, preview(job))
    assert run(run_id)["state"] == "waiting"
    assert run(run_id)["held"] is None
    assert cluster_kill(cid, True, "storage alarm")["runsHeld"] == [
        {"id": run_id, "cluster": run(run_id)["cluster"], "held": True, "step": "drain", "node": first, "emptied": None}]
    try:
        r = run(run_id)
        assert (r["state"], r["phase"], r["stepDeadline"], r["waiting"]) == ("waiting", "held", None, None), r
        held = r["held"]
        assert (held["reason"], held["scope"], held["emptied"], held["switchOn"]) == ("storage alarm", "cluster", None, True) and held["by"], held
        assert held["switchScope"] == "cluster", held
        assert confirm(run_id, "drain", 1).status_code == 409  # a click does nothing now
        refused = post(run_id, "continue")
        assert refused.status_code == 409 and refusal_codes(refused) == {"kill_switch"}, refused.text
        assert "kill_switch" in refusal_codes(start(cid))
        # a pretend run is refused only because a run is active: it changes nothing
        pretend = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, json={"mode": "pretend"}, timeout=10)
        assert refusal_codes(pretend) == {"run_active"}
        state = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-settings", headers=HEADERS, timeout=10).json()
        assert state["cluster"]["on"] is True and state["cluster"]["reason"] == "storage alarm"
    finally:
        cluster_kill(cid, False)
    r = run(run_id)
    assert (r["phase"], r["held"]["switchOn"]) == ("held", False) and jobs(first) == []  # off alone moves nothing
    assert post(run_id, "continue").json()["outcome"] == "continued"
    assert run(run_id)["held"] is None
    job = one(first, "cluster_pretend")  # checked again before the click
    answer(job, preview(job))
    assert run(run_id)["phase"] == "confirm"
    events = {(e["kind"], e["result"]): e for e in timeline(run_id)}
    assert events["kill_switch", "asked"]["t"]["message"]["c"] == "hold.event.asked_because"
    assert codes(events["kill_switch", "held"]["t"]["message"]) >= {"hold.event.held", "steps.kill.cluster_because"}
    assert events["continue", "continued"]["by"] == held["by"]
    outcomes = [e["details"]["outcome"] for e in audit("cluster_run.continue", run_id)]
    assert sorted(o.split(":")[0] for o in outcomes) == ["goes on", "refused"], outcomes
    assert any(e["details"]["runs"] and e["details"]["runs"][0]["id"] == run_id for e in audit("cluster_run.kill_switch", cid))
    assert refusal_codes(post(run_id, "continue")) == {"not_held"}
    stop(run_id)
    assert post(run_id, "continue").status_code == 409


def test_the_global_kill_switch_finishes_the_running_step_then_holds_the_emptied_node(cluster):  # noqa: F811
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    job = one(first, "cluster_pretend")
    answer(job, preview(job))
    assert confirm(run_id, "drain", 1).status_code == 200
    step = one(first, "cluster_step")
    requests.post(f"{API_URL}/api/v1/jobs/instances/{step['instanceId']}/start", headers=AGENT, timeout=10)
    switch = f"{API_URL}/api/v1/settings/cluster-runs/kill-switch"
    try:
        r = requests.put(switch, headers=HEADERS, json={"on": True, "reason": "test"}, timeout=10)
        assert r.status_code == 200, r.text
        r = run(run_id)
        assert (r["state"], r["phase"], r["held"]["since"], r["held"]["scope"]) == ("running", "execute", None, "global"), r
        answer(step, step_result(step))
        r = run(run_id)
        assert (r["state"], r["phase"], r["held"]["emptied"]) == ("waiting", "held", first) and jobs(first) == [], r
        assert start(cid).status_code == 409
    finally:
        requests.put(switch, headers=HEADERS, json={"on": False}, timeout=10)
    # Stop ends it, with the commands to bring the node back by hand
    stop(run_id)
    r = run(run_id)
    assert r["state"] == "stopped" and r["stopDetail"]["manualRollback"], r


def test_letting_a_run_go_on_needs_the_permission_and_a_run(cluster):  # noqa: F811
    cid, first, _, _ = cluster()
    run_id = start(cid).json()["id"]
    assert post(run_id, "continue", headers=AGENT).status_code in (401, 403)
    assert post("00000000-0000-0000-0000-000000000000", "continue").status_code == 404
    assert refusal_codes(post(run_id, "continue")) == {"not_held"}
    stop(run_id)
