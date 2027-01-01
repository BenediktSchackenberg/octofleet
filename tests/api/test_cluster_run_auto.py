"""Cluster runs, automatic mode (cluster_run_auto.py): off by default, the opt-in refused before N successful confirmed
runs (N admin-settable), automatic runs without clicks that still check before every step, touch only nodes with
installs and stop like confirmed ones (switching the cluster's automatic runs off), the cluster's pre/post scripts with
their output in the run record (a failing pre script stops before anything changed), the automatic start inside the
window, the admin's time limits, the alerts, the permissions. Agents simulated through the agent API (invented names)."""
import json
import time
import uuid

import requests

from test_cluster_run_confirm import (  # noqa: F401 - fixtures
    API_URL, HEADERS, NO_STORAGE, answer, cluster, confirm, jobs, one, preview, repush, run, start, step_result,
    through, wait_for, windows,
)
from test_cluster_run_confirm import AU7, BOOTED_LONG_AGO, ROLLUP, ready, restart_ok
from test_cluster_run_confirm import approved_kbs, codes, short_window, timeline, update_job, windows_update, wu_result
from test_cluster_runs import viewer

SETTINGS = f"{API_URL}/api/v1/settings/cluster-runs"


def put(url, body, headers=HEADERS):
    return requests.put(url, headers=headers, json=body, timeout=15)


def state(cid):
    r = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-settings", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def confirmed_run(cid, first, second):
    """One successful confirmed run (no installs, no S2D)"""
    run_id = start(cid).json()["id"]
    through(run_id, first, 1, NO_STORAGE)
    through(run_id, second, 2, NO_STORAGE)
    job = one(second, "cluster_pretend")
    answer(job, preview(job))
    assert confirm(run_id, "rebalance", 2).status_code == 200
    job = one(second, "cluster_step")
    answer(job, step_result(job))
    assert run(run_id)["outcome"] == "completed"
    # C8-15: the cluster read the run asked for (of the first node, during the second one's turn) - its agent runs it
    reads = [j for host in (first, second) for j in jobs(host) if j["commandType"] == "inventory"]
    assert len(reads) == 1, reads
    answer(reads[0], {})
    return run_id


def opted_in(cluster_fixture):
    """A cluster with one confirmed run and its automatic runs on (N set to 1 for the test; restored by the caller)"""
    cid, first, second, ids = cluster_fixture()
    assert put(SETTINGS, {"confirmedRunsRequired": 1}).status_code == 200
    confirmed_run(cid, first, second)
    r = put(f"{API_URL}/api/v1/clusters/{cid}/auto", {"on": True})
    assert r.status_code == 200, r.text
    return cid, first, second, ids


def automatic_run(cid):
    """The run the upkeep started on its own (installs wait, the window is open)"""
    found = wait_for(lambda: [x for x in requests.get(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, timeout=10).json()["runs"]
                              if x["mode"] == "auto"], 20)
    assert found[0]["startedBy"] == "automatic"
    return found[0]["id"]


def restore():
    put(SETTINGS, {"confirmedRunsRequired": 3, "timeouts": {}, "healthWait": {}})


def script_result(job, success=True, output="pre ok"):
    iid = job["instanceId"]
    assert requests.post(f"{API_URL}/api/v1/jobs/instances/{iid}/start", headers={"X-API-Key": HEADERS["X-API-Key"]}, timeout=10).status_code == 200
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{iid}/result", headers={"X-API-Key": HEADERS["X-API-Key"], "Content-Type": "application/json"},
                      timeout=10, json={"success": success, "exitCode": 0 if success else 3, "stdout": output,
                                        "stderr": "" if success else "storage not ready"})
    assert r.status_code == 200, r.text


def test_automatic_runs_are_off_and_refused_before_n_confirmed_runs(cluster):
    cid, first, second, _ = cluster()
    s = state(cid)
    assert s["auto"]["on"] is False and s["confirmedRuns"] == 0 and s["confirmedRunsRequired"] == 3
    r = put(f"{API_URL}/api/v1/clusters/{cid}/auto", {"on": True})
    assert r.status_code == 409
    refusal = r.json()["refusals"][0]
    assert (refusal["code"], refusal["count"], refusal["required"]) == ("auto_needs_confirmed_runs", 0, 3)
    # an automatic run is refused while they are off
    r = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, json={"mode": "auto"}, timeout=10)
    assert r.status_code == 409 and "auto_not_enabled" in [x["code"] for x in r.json()["refusals"]]
    # one confirmed run counts; still refused with N = 3
    confirmed_run(cid, first, second)
    assert state(cid)["confirmedRuns"] == 1
    r = put(f"{API_URL}/api/v1/clusters/{cid}/auto", {"on": True})
    assert r.status_code == 409 and r.json()["refusals"][0]["count"] == 1
    audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.auto", "limit": 50}, timeout=10)
    assert any(e.get("resource_id") == cid for e in audit.json()["entries"])
    try:
        assert put(SETTINGS, {"confirmedRunsRequired": 1}).status_code == 200
        r = put(f"{API_URL}/api/v1/clusters/{cid}/auto", {"on": True})
        assert r.status_code == 200 and r.json()["auto"]["on"] is True
        assert put(f"{API_URL}/api/v1/clusters/{cid}/auto", {"on": False}).json()["auto"]["on"] is False
    finally:
        restore()


def test_an_automatic_run_needs_no_click_runs_the_scripts_and_skips_nodes_without_installs(cluster):
    try:
        cid, first, second, ids = opted_in(cluster)
        r = put(f"{API_URL}/api/v1/clusters/{cid}/scripts", {"pre": "Write-Output 'pre check'", "post": "Write-Output 'post check'"})
        assert r.status_code == 200, r.text
        repush(cid, first, restartPending=False)  # the first node: nothing to install, no restart pending
        mine = windows_update(second, ids[second])  # only the second node has something to install: the upkeep starts the run
        run_id = automatic_run(cid)
        # C7-1: the server's own note of an automatic start, coded (the run page shows it in the reader's language)
        r = run(run_id)
        assert (r["reason"], r["t"]["reason"]["c"]) == ("started automatically: installations wait for the maintenance window",
                                                        "auto.started"), r["reason"]
        # the first node: nothing to do - not touched (no job at all)
        assert jobs(first) == []
        # the second node: pre script, then every step without a click
        job = one(second, "powershell")
        payload = json.loads(job["commandPayload"])
        assert payload["script"] == "Write-Output 'pre check'" and payload["clusterRunId"] == run_id
        script_result(job, output="pre check\nall good")
        for step, how in (("drain", "do"), ("maintenance_on", "skip"), ("install", "do")):
            job = one(second, "cluster_pretend")
            assert json.loads(job["commandPayload"])["from"] == step
            answer(job, preview(job, "skip", "not S2D") if how == "skip" else preview(job))
            assert run(run_id)["state"] == "running"  # never waiting
            if step == "drain":
                job = one(second, "cluster_step")
                answer(job, step_result(job))
        wu_result(one(second, mine))
        job = wait_for(lambda: jobs(second, "cluster_pretend"))[0]
        assert json.loads(job["commandPayload"])["from"] == "restart"
        answer(job, preview(job))
        job = one(second, "cluster_step")
        assert json.loads(job["commandPayload"])["mode"] == "auto"
        answer(job, step_result(job))
        job = wait_for(lambda: jobs(second, "cluster_pretend"), 30)[0]
        booted = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 1))
        answer(job, preview(job, "skip", "not S2D", booted=booted))
        for step in ("resume", "wait_healthy", "update_check", "failback"):
            if step not in ("wait_healthy", "update_check"):
                job = one(second, "cluster_pretend")
                assert json.loads(job["commandPayload"])["from"] == step
                answer(job, preview(job))
            job = one(second, "cluster_step")
            answer(job, step_result(job))
        job = one(second, "powershell")
        assert json.loads(job["commandPayload"])["script"] == "Write-Output 'post check'"
        script_result(job, output="post check")
        job = one(second, "cluster_pretend")
        assert json.loads(job["commandPayload"])["from"] == "rebalance"
        answer(job, preview(job))
        job = one(second, "cluster_step")
        answer(job, step_result(job))
        r = run(run_id)
        assert (r["state"], r["outcome"]) == ("finished", "completed"), r
        assert r["startedBy"] == "automatic" and r["mode"] == "auto"
        results = {(x["step"], x["result"]) for x in r["nodes"][1]["results"]}
        assert {("pre_script", "done"), ("post_script", "done"), ("drain", "done")} <= results
        assert not any(x["kind"] == "confirm" for n in r["nodes"] for x in n["results"])
        pre = next(x for x in r["nodes"][1]["results"] if x["step"] == "pre_script")
        assert pre["detail"]["output"] == "pre check\nall good"
        assert ("pre_script", "skipped") in {(x["step"], x["result"]) for x in r["nodes"][0]["results"]}
        # the run shows the scripts' length and hash, not their text
        assert r["settings"]["scripts"]["pre"]["length"] == len("Write-Output 'pre check'")
        assert "Write-Output 'pre check'" not in json.dumps(r["settings"])
        assert state(cid)["auto"]["on"] is True
        # C7-1: the scripts' events and results and the untouched node are coded; no event of the run is plain English
        assert pre["detail"]["t"]["reason"]["c"] == "steps.script.ok"
        # (a "step" event is the agent's own line: this fake agent sends it without its code - test_cluster_run_confirm's
        # C7-1 test has the agent's codes)
        events = [e for e in timeline(run_id) if e["kind"] != "step"]
        assert [e for e in events if not (e.get("t") or {}).get("message")] == [], \
            [(e["kind"], e["result"], e["message"]) for e in events if not (e.get("t") or {}).get("message")]
        used = {c for e in events for c in codes(e["t"]["message"])}
        assert {"steps.event.script_out", "steps.event.step_result", "steps.script.ok", "steps.event.not_touched",
                "steps.untouched_auto"} <= used, used
        out = next(e for e in events if e["t"]["message"]["c"] == "steps.event.script_out")
        script = "Write-Output 'pre check'"
        assert out["message"] == f"pre_script of {second} handed out ({len(script)} characters, at most 15 min)", out
    finally:
        restore()


def test_a_failing_pre_script_stops_before_anything_changes_and_switches_automatic_runs_off(cluster):
    try:
        cid, first, second, ids = opted_in(cluster)
        assert put(f"{API_URL}/api/v1/clusters/{cid}/scripts", {"pre": "exit 3"}).status_code == 200
        windows_update(first, ids[first])
        run_id = automatic_run(cid)
        script_result(wait_for(lambda: jobs(first, "powershell"))[0], success=False, output="checking\nnot ready")
        r = run(run_id)
        assert r["state"] == "failed" and "pre script failed" in r["reason"] and "nothing on the node was changed" in r["reason"]
        # C7-1: the stop and why the automatic runs went off, coded (the script's own error text a value, as it is)
        assert r["t"]["reason"]["c"] == "steps.script.stop_pre" and "steps.script.failed" in codes(r["t"]["reason"]), r["t"]
        # no drain, no other step (the node's installation goes its normal way again: the run no longer holds it)
        assert [j for j in jobs(first) if j["commandType"].startswith("cluster_")] == []
        s = state(cid)
        assert s["auto"]["on"] is False and run_id in s["auto"]["offReason"]
        assert s["auto"]["offReason"] == f"run {run_id} failed: {r['reason']}"
        assert s["auto"]["t"]["offReason"]["c"] == "auto.off_failed" and "steps.script.stop_pre" in codes(s["auto"]["t"]["offReason"])
        # switched on again: no reason, no code left
        assert put(f"{API_URL}/api/v1/clusters/{cid}/auto", {"on": True}).status_code == 200
        s = state(cid)
        assert s["auto"]["offReason"] is None and "t" not in s["auto"], s["auto"]
    finally:
        restore()


def test_a_confirmed_run_shows_the_pre_script_and_waits_for_its_click(cluster):
    """A confirmed run of a cluster with a pre script: the script is shown (the admin's own text) with a coded action and
    reason, and runs only after the click; its result is coded like every step's"""
    cid, first, second, ids = cluster()
    try:
        assert put(f"{API_URL}/api/v1/clusters/{cid}/scripts", {"pre": "Write-Output 'ready'"}).status_code == 200
        run_id = start(cid).json()["id"]
        r = run(run_id)
        assert (r["state"], r["currentStep"], r["waiting"]["step"]) == ("waiting", "pre_script", "pre_script"), r
        shown = r["waiting"]["preview"]
        assert shown["command"] == "Write-Output 'ready'" and shown["action"] == f"would run the cluster's pre script on {first}"
        assert (shown["t"]["action"]["c"], shown["t"]["reason"]["c"]) == ("steps.script.action_pre", "steps.script.reason")
        assert jobs(first, "powershell") == []  # nothing before the click
        waiting = [e for e in timeline(run_id) if e["kind"] == "waiting"]
        assert waiting[-1]["t"]["message"]["c"] == "steps.event.waiting"
        assert confirm(run_id, "pre_script", 1).status_code == 200
        script_result(one(first, "powershell"), success=False, output="not ready")
        r = run(run_id)
        assert r["state"] == "failed" and r["t"]["reason"]["c"] == "steps.script.stop_pre", r
        assert r["stopDetail"]["step"] == "pre_script" and r["stopDetail"]["node"] == first
    finally:
        put(f"{API_URL}/api/v1/clusters/{cid}/scripts", {"pre": None, "post": None})


def test_a_user_started_automatic_run_touches_only_nodes_with_something_to_do(cluster):
    try:
        cid, first, second, _ = opted_in(cluster)
        # no node has anything to install or a restart pending: an automatic run does not start
        repush(cid, first, restartPending=False)
        repush(cid, second, restartPending=False)
        r = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, json={"mode": "auto"}, timeout=10)
        assert r.status_code == 409 and "nothing_to_do" in [x["code"] for x in r.json()["refusals"]], r.text
        # the second node has a restart pending: it goes through the run (restart only); the first is not touched
        repush(cid, second, restartPending=True)
        r = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, json={"mode": "auto"}, timeout=10)
        assert r.status_code == 200, r.text
        run_id = r.json()["id"]
        assert jobs(first) == []
        job = one(second, "cluster_pretend")
        assert json.loads(job["commandPayload"])["from"] == "drain"
        r = run(run_id)
        assert r["nodes"][0]["name"] == first or r["nodes"][1]["name"] == first
        mine = next(n for n in r["nodes"] if n["name"] == first)
        assert mine["results"][0]["result"] == "skipped" and "not touched" in mine["results"][0]["message"]
        assert r["settings"]["untouched"] == {first: True}
        # a stop of an automatic run switches them off
        requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, json={"reason": "test end"}, timeout=10)
        assert run(run_id)["state"] == "stopped"
        assert state(cid)["auto"]["on"] is False
    finally:
        restore()


def test_admin_time_limits_apply_to_new_runs_and_settings_are_validated(cluster):
    try:
        r = put(SETTINGS, {"confirmedRunsRequired": 3, "timeouts": {"drain": 45, "pre_script": 5}})
        assert r.status_code == 200, r.text
        assert r.json()["effectiveTimeouts"]["drain"] == 45 and r.json()["effectiveTimeouts"]["failback"] == 30
        for bad in ({"confirmedRunsRequired": 0}, {"timeouts": {"drain": 0}}, {"timeouts": {"nonsense": 5}},
                    {"healthWait": {"healthyReads": 0}}, {"healthWait": {"minWaitSeconds": 3600}}):
            assert put(SETTINGS, bad).status_code == 422
        # the health wait: 2 min minimum, 4 healthy reads in a row (the rest: defaults)
        r = put(SETTINGS, {"confirmedRunsRequired": 3, "timeouts": {"drain": 45, "pre_script": 5},
                           "healthWait": {"minWaitSeconds": 120, "healthyReads": 4}})
        assert r.status_code == 200, r.text
        assert r.json()["effectiveHealthWait"] == {"minWaitSeconds": 120, "healthyReads": 4, "readIntervalSeconds": 30, "stuckMinutes": 20}
        cid, first, _, _ = cluster()
        run_id = start(cid).json()["id"]
        assert run(run_id)["settings"]["timeouts"]["drain"] == 45
        assert run(run_id)["settings"]["healthWait"] == {"minWaitSeconds": 120, "healthyReads": 4, "readIntervalSeconds": 30,
                                                        "stuckMinutes": 20}
        requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, timeout=10)
        audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.settings", "limit": 20}, timeout=10)
        assert audit.json()["entries"], audit.text
    finally:
        restore()


def test_permissions_and_script_text_only_for_admins(cluster):
    cid, _, _, _ = cluster()
    _, as_viewer = viewer()
    assert put(f"{API_URL}/api/v1/clusters/{cid}/auto", {"on": True}, as_viewer).status_code == 403
    assert put(f"{API_URL}/api/v1/clusters/{cid}/scripts", {"pre": "x"}, as_viewer).status_code == 403
    assert requests.get(f"{API_URL}/api/v1/clusters/{cid}/scripts", headers=as_viewer, timeout=10).status_code == 403
    assert put(SETTINGS, {"confirmedRunsRequired": 1}, as_viewer).status_code == 403
    assert requests.get(SETTINGS, headers=as_viewer, timeout=10).status_code == 200
    assert put(f"{API_URL}/api/v1/clusters/{cid}/scripts", {"pre": "Write-Output 1", "post": None}).status_code == 200
    seen = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-settings", headers=as_viewer, timeout=10).json()
    assert seen["scripts"]["pre"]["length"] == 14 and "Write-Output" not in json.dumps(seen)
    assert requests.get(f"{API_URL}/api/v1/clusters/{cid}/scripts", headers=HEADERS, timeout=10).json()["pre"] == "Write-Output 1"
    assert put(f"{API_URL}/api/v1/clusters/{cid}/scripts", {"pre": 5}).status_code == 422
    assert put(f"{API_URL}/api/v1/clusters/{uuid.uuid4()}/auto", {"on": False}).status_code == 404
    audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.scripts", "limit": 20}, timeout=10)
    assert any(e.get("resource_id") == cid for e in audit.json()["entries"])


def test_alerts_on_waiting_and_on_stop(cluster):
    cid, first, _, _ = cluster()
    channel = requests.post(f"{API_URL}/api/v1/alert-channels", headers=HEADERS, timeout=10, json={
        "name": f"crun-{uuid.uuid4().hex[:6]}", "channel_type": "discord", "config": {"webhook_url": "http://127.0.0.1:9/hook"}}).json()
    rules = []
    try:
        for event in ("cluster_run_waiting_for_confirmation", "cluster_run_stopped"):
            r = requests.post(f"{API_URL}/api/v1/alert-rules", headers=HEADERS, timeout=10, json={
                "name": f"crun {event}", "event_type": event, "condition": {"cluster_id": cid}, "channel_id": channel["id"],
                "cooldown_minutes": 0})
            assert r.status_code == 200, r.text
            rules.append(r.json()["id"])
        run_id = start(cid).json()["id"]
        job = one(first, "cluster_pretend")
        answer(job, preview(job))
        requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, json={"reason": "alert test"}, timeout=10)

        def sent():
            rows = requests.get(f"{API_URL}/api/v1/alert-history?limit=200", headers=HEADERS, timeout=10).json()
            mine = [h for h in rows if (json.loads(h["event_data"]) if isinstance(h["event_data"], str) else h["event_data"]).get("run_id") == run_id]
            return mine if len(mine) >= 2 else None
        rows = wait_for(sent, 20)
        # C9-9: event_data is the object (the bell reads its message and node), never JSON text
        assert all(isinstance(h["event_data"], dict) for h in rows), [type(h["event_data"]) for h in rows]
        data = {h["event_type"]: h["event_data"] for h in rows}
        assert data["cluster_run_waiting_for_confirmation"]["step"] == "drain" and data["cluster_run_waiting_for_confirmation"]["node"] == first
        assert data["cluster_run_stopped"]["state"] == "stopped" and "alert test" in data["cluster_run_stopped"]["message"]
    finally:
        for rule in rules:
            requests.delete(f"{API_URL}/api/v1/alert-rules/{rule}", headers=HEADERS, timeout=10)
        requests.delete(f"{API_URL}/api/v1/alert-channels/{channel['id']}", headers=HEADERS, timeout=10)


def test_a_stuck_repair_stops_the_run_and_its_alert_says_why(cluster):
    """wait_healthy: the agent reports a stuck repair (failed) - the run stops there, the node is left as it is, and the
    stop alert carries the agent's reason"""
    cid, first, _, _ = cluster()
    channel = requests.post(f"{API_URL}/api/v1/alert-channels", headers=HEADERS, timeout=10, json={
        "name": f"crun-{uuid.uuid4().hex[:6]}", "channel_type": "discord", "config": {"webhook_url": "http://127.0.0.1:9/hook"}}).json()
    rule = requests.post(f"{API_URL}/api/v1/alert-rules", headers=HEADERS, timeout=10, json={
        "name": "crun stuck", "event_type": "cluster_run_stopped", "condition": {"cluster_id": cid}, "channel_id": channel["id"],
        "cooldown_minutes": 0}).json()["id"]
    try:
        run_id = start(cid).json()["id"]
        for step, how in (("drain", "confirm"), ("maintenance_on", "skip"), ("install", "confirm"), ("maintenance_off", "skip"),
                          ("resume", "confirm")):
            job = one(first, "cluster_pretend")
            assert json.loads(job["commandPayload"])["from"] == step
            if how == "skip":
                answer(job, preview(job, "skip", "not S2D"))
                continue
            answer(job, preview(job))
            assert confirm(run_id, step, 1).status_code == 200
            if step != "install":
                job = one(first, "cluster_step")
                answer(job, step_result(job, drained=[] if step == "drain" else None))
        job = one(first, "cluster_step")
        assert json.loads(job["commandPayload"])["step"] == "wait_healthy"
        why = "the storage repair is stuck: job Repair0 at 40% has not moved for 20 min; the run stops here, the node is left as it is"
        answer(job, step_result(job, "failed", why), success=False)
        r = run(run_id)
        assert r["state"] == "failed" and why in r["reason"] and r["stopDetail"]["step"] == "wait_healthy", r

        def sent():
            rows = requests.get(f"{API_URL}/api/v1/alert-history?limit=200", headers=HEADERS, timeout=10).json()
            return [h for h in rows if (json.loads(h["event_data"]) if isinstance(h["event_data"], str) else h["event_data"]).get("run_id") == run_id]
        rows = wait_for(sent, 20)
        data = json.loads(rows[0]["event_data"]) if isinstance(rows[0]["event_data"], str) else rows[0]["event_data"]
        assert data["step"] == "wait_healthy" and data["node"] == first and "the storage repair is stuck: job Repair0 at 40%" in data["message"]
    finally:
        requests.delete(f"{API_URL}/api/v1/alert-rules/{rule}", headers=HEADERS, timeout=10)
        requests.delete(f"{API_URL}/api/v1/alert-channels/{channel['id']}", headers=HEADERS, timeout=10)


def test_an_automatic_staged_run_installs_by_itself_and_restarts_only_with_an_ok(cluster):
    """No clicks, but a person's OK before the restarts; a start that is refused says why on the cluster's page"""
    url = None
    try:
        cid, first, second, ids = opted_in(cluster)
        url = f"{API_URL}/api/v1/clusters/{cid}/auto"
        assert state(cid)["auto"]["staged"] is False  # off until someone switches it on
        for body in ({}, {"staged": "yes"}, {"on": None}, {"staged": True, "when": "now"}):  # never "now" by itself
            assert put(url, body).status_code == 422, body
        r = put(url, {"staged": True})
        assert r.status_code == 200 and (r.json()["auto"]["on"], r.json()["auto"]["staged"]) == (True, True), r.text
        audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "cluster_run.auto", "limit": 50}, timeout=10)
        assert any(e.get("resource_id") == cid and e["details"].get("outcome") == "staged" for e in audit.json()["entries"])
        # AUOptions not read: due, but refused - the page gets the reason, no run starts
        mine = windows_update(first, ids[first])
        blocked = wait_for(lambda: state(cid)["auto"]["blocked"], 20)
        assert {"staged_auto_install", "staged_not_read"} <= {x["code"] for x in blocked["refusals"]}, blocked
        # put right: it starts by itself and installs without a click
        for host in (first, second):
            repush(cid, host, **AU7)
        run_id = automatic_run(cid)
        r = run(run_id)
        assert r["settings"]["staged"] is True and r["t"]["reason"]["c"] == "auto.started_staged" and state(cid)["auto"]["blocked"] is None, r
        wu_result(wait_for(lambda: [j for j in jobs(first) if str(j["jobId"]) == str(mine)])[0])
        for host, pending in ((first, True), (second, False)):
            job = wait_for(lambda h=host: jobs(h, "cluster_step"))[0]
            assert json.loads(job["commandPayload"])["step"] == "wait_healthy"
            answer(job, {**step_result(job, restartPending=pending, pendingRollups=[ROLLUP] if pending else []), "bootedAt": BOOTED_LONG_AGO})
        r = run(run_id)
        assert (r["state"], r["phase"], r["restartWait"]["nodes"]) == ("waiting", "restart_ok", [first]), r
        assert jobs(first) == [] and jobs(second) == []  # nothing restarts by itself
        assert restart_ok(run_id).status_code == 200
        ready(first)
        ready(second, pending=False)
        assert ready(first)["from"] == "drain"
        job = one(first, "cluster_step")  # and from here without clicks again
        assert (json.loads(job["commandPayload"])["step"], json.loads(job["commandPayload"])["mode"]) == ("drain", "auto")
        requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, json={"reason": "test end"}, timeout=10)
    finally:
        if url:
            put(url, {"on": False, "staged": False})
        restore()


def all_day(node_uuid):
    """A window open every day all day that the test itself deletes (the windows fixture keeps its own)"""
    r = requests.post(f"{API_URL}/api/v1/maintenance-windows", headers=HEADERS, timeout=10, json={
        "name": f"crun-day-{uuid.uuid4().hex[:6]}", "startTime": "00:00", "endTime": "23:59:59", "daysOfWeek": [1, 2, 3, 4, 5, 6, 7],
        "timezone": "UTC", "targetType": "node", "targetId": node_uuid})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def drop_window(window_id):
    requests.delete(f"{API_URL}/api/v1/maintenance-windows/{window_id}", headers=HEADERS, timeout=10)


def test_r3_3_an_automatic_run_never_installs_drivers_or_firmware(cluster):
    # R3-3 (2026-12-19): drivers and firmware only in a confirmed run, with an OK per node - never automatic
    cid, first, _, ids = cluster()
    driver, = approved_kbs(first, [(None, "driver", "Contoso - Storage - 1.2.3")])
    update_job(ids[first], [driver])
    for accept in (None, {"drivers": [first]}):  # the OK does not count for an automatic run
        body = {"mode": "auto", **({"accept": accept} if accept else {})}
        r = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, json=body, timeout=10)
        assert r.status_code == 409, r.text
        refused = [x for x in r.json()["refusals"] if x["code"] == "driver_in_auto"]
        assert [(x["node"], [u["kb"] for u in x["updates"]]) for x in refused] == [(first, [driver])], r.text
        assert "only in a confirmed run" in refused[0]["message"]
    plan = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-plan", headers=HEADERS, params={"mode": "auto"}, timeout=10).json()
    assert "driver_in_auto" in [x["code"] for x in plan["refusals"]] and "driver_needs_ok" not in [x["code"] for x in plan["refusals"]]


def test_r3_4_the_estimate_uses_the_admin_time_limits_and_the_scripts(cluster):
    try:
        cid, _, _, _ = cluster()
        plain = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-plan", headers=HEADERS, params={"mode": "auto"}, timeout=10).json()
        assert plain["order"][0]["turn"]["source"] == "limits" and plain["order"][0]["turn"]["seconds"] == 382 * 60
        assert put(SETTINGS, {"confirmedRunsRequired": 3, "timeouts": {"drain": 45, "pre_script": 20}}).status_code == 200
        assert put(f"{API_URL}/api/v1/clusters/{cid}/scripts", {"pre": "Write-Output 'pre'"}).status_code == 200
        turn = requests.get(f"{API_URL}/api/v1/clusters/{cid}/run-plan", headers=HEADERS, params={"mode": "confirm"},
                            timeout=10).json()["order"][0]["turn"]
        # 382 min + 15 (drain 45 instead of 30) + 20 (the pre script) = 417 min
        assert turn["seconds"] == 417 * 60 and turn["text"].startswith("6 h 57 min"), turn
    finally:
        restore()


def test_r3_4_an_automatic_run_pauses_for_its_window_and_does_not_stop(cluster):
    # R3-4 (2026-12-19): the node's turn (measured + 5 min, + the 15 min pre script) does not fit the 10 minutes its window
    # has left: the automatic run pauses before the node (nothing runs on it) instead of stopping
    own = []
    try:
        cid, first, second, ids = cluster(window=False)
        own += [all_day(ids[first]), all_day(ids[second])]
        assert put(SETTINGS, {"confirmedRunsRequired": 1}).status_code == 200
        confirmed_run(cid, first, second)
        assert put(f"{API_URL}/api/v1/clusters/{cid}/auto", {"on": True}).status_code == 200
        assert put(f"{API_URL}/api/v1/clusters/{cid}/scripts", {"pre": "Write-Output 'pre'"}).status_code == 200
        drop_window(own.pop())
        own.append(short_window(ids[second], 10))
        repush(cid, first, restartPending=False)
        repush(cid, second, restartPending=True)
        r = requests.post(f"{API_URL}/api/v1/clusters/{cid}/runs", headers=HEADERS, json={"mode": "auto"}, timeout=10)
        assert r.status_code == 200, r.text
        run_id = r.json()["id"]
        r = run(run_id)
        assert (r["state"], r["phase"], r["currentStep"], r["position"]) == ("waiting", "window", "pre_script", 2), r
        assert "its turn needs" in r["windowWait"]["message"] and "pre/post scripts 15 min" in r["windowWait"]["message"]
        assert jobs(second) == [] and state(cid)["auto"]["on"] is True  # paused: nothing ran, still switched on
        requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=HEADERS, json={"reason": "test end"}, timeout=10)
        assert run(run_id)["state"] == "stopped"
    finally:
        for w in own:
            drop_window(w)
        restore()
