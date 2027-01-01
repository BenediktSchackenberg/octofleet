"""The nodes' own events in a confirmed run and the notice of the person who started it, over HTTP with simulated agents
(invented names): a role that does not move says why, the bell entry follows the run, only its starter has it."""
import json
import uuid

import pytest
import requests
from test_cluster_run_confirm import (  # noqa: F401 - the fixtures
    AGENT,
    API_URL,
    HEADERS,
    WINDOWS,
    answer,
    cluster,
    confirm,
    jobs,
    one,
    preview,
    run,
    start,
    step_result,
    windows,
)
from test_cluster_runs import viewer

VMMS = "Microsoft-Windows-Hyper-V-VMMS"


def knows_events(*hosts):
    for host in hosts:
        r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30, json={
            "hostname": host, "nodeId": host, "system": {"os": {**WINDOWS, "agentVersion": "0.12.2.0", "agentCapabilities": ["cluster_events"]}}})
        assert r.status_code == 200, r.text


def notices(headers=HEADERS):
    r = requests.get(f"{API_URL}/api/v1/notices", headers=headers, timeout=10)
    assert r.status_code == 200, r.text
    return {n["id"]: n for n in r.json()["notices"]}


def both(host):
    """The check and the question for the events: one poll hands out both"""
    found = {j["commandType"]: j for j in jobs(host)}
    return found["cluster_pretend"], found.get("cluster_events")


def answer_events(host, *events, job=None):
    answer(job or one(host, "cluster_events"), {"kind": "cluster_events_result", "events": list(events), "logs": [{"log": "System", "count": len(events)}]})


@pytest.mark.parametrize("current", [True, False], ids=["current agents", "older agents"])
def test_a_drain_that_failed_says_why(cluster, current):  # noqa: F811
    cid, first, second, ids = cluster()
    if current:
        knows_events(first, second)
    run_id = start(cid).json()["id"]
    assert notices().get(run_id) is None  # nothing to say yet
    job, asked = both(first)
    assert (asked is not None) == current
    answer(job, preview(job))
    if current:
        assert run(run_id)["phase"] == "preview"  # a moment for the nodes' answers
        answer_events(first, job=asked)
        answer_events(second)
    assert run(run_id)["phase"] == "confirm"
    wait = notices()[run_id]
    assert (wait["state"], wait["data"]["step"], wait["data"]["node"], wait["shown"]) == ("waiting", "drain", first, False)
    shown = [requests.post(f"{API_URL}/api/v1/notices/{run_id}/shown", headers=HEADERS, timeout=10, json={"version": wait["version"]}).json()
             for _ in range(2)]
    assert shown == [{"first": True}, {"first": False}]
    user_id, other = viewer()
    try:
        assert run_id not in notices(other)
        assert requests.post(f"{API_URL}/api/v1/notices/{run_id}/shown", headers=other, timeout=10, json={"version": wait["version"]}).json() == {"first": False}
    finally:
        requests.delete(f"{API_URL}/api/v1/users/{user_id}", headers=HEADERS, timeout=10)
    assert requests.get(f"{API_URL}/api/v1/notices", timeout=10).status_code == 401

    assert confirm(run_id, "drain", 1).status_code == 200
    assert run_id not in notices()
    job = one(first, "cluster_step")
    progress = f"{API_URL}/api/v1/jobs/instances/{job['instanceId']}/progress"
    r = requests.post(progress, headers=AGENT, timeout=10, json={"roles": [{"name": "FS-DATA", "type": 100}], "resources": [
        {"name": "Health", "type": "Health Service", "role": "SDDC Group", "state": 130}]})
    assert r.status_code == 200, r.text
    state = run(run_id)["drainState"]
    assert (state["roles"][0]["name"], state["resources"][0]["state"]) == ("FS-DATA", 130)
    answer(job, step_result(job, "failed", "a role did not move"), success=False)
    assert requests.post(progress, headers=AGENT, timeout=10, json={"roles": [], "resources": []}).status_code == 404
    failed = run(run_id)
    assert (failed["state"], failed["drainState"]) == ("failed", None)
    end = notices()[run_id]
    assert (end["state"], end["data"]["step"], end["data"]["node"]) == ("failed", "drain", first)

    text = f"{API_URL}/api/v1/cluster-runs/{run_id}/text"
    if not current:
        assert jobs(first, "cluster_events") == jobs(second, "cluster_events") == []
        assert {(r["node"], r["reasonCode"]) for r in failed["eventReads"]} == {(n, "agent_too_old") for n in (first, second)}
        assert "Cluster events not read on: " in requests.get(text, headers=HEADERS, timeout=10).text
        return
    answer_events(first, {"id": 21024, "time": "2026-12-25T10:00:00Z", "level": 2, "provider": VMMS, "log": f"{VMMS}-Admin",
                          "text": "The move of 'VM1' failed. (0x8007000E)", "recordId": 1})
    answer_events(second)
    reads = {r["node"]: r for r in run(run_id)["eventReads"] if r["purpose"] == "moves"}
    assert reads[second]["events"] == [] and [(e["id"], e["hint"]) for e in reads[first]["events"]] == [(21024, "memory")]
    assert "event 21024: The move of 'VM1' failed. (0x8007000E)" in requests.get(text, headers=HEADERS, timeout=10).text
    diagnostics = requests.get(f"{API_URL}/api/v1/cluster-runs/{run_id}/diagnostics", headers=HEADERS, timeout=10)
    assert "The move of 'VM1' failed" in json.dumps(diagnostics.json())


def test_a_lost_quorum_stops_before_the_next_step(cluster):  # noqa: F811
    cid, first, second, ids = cluster()
    knows_events(first, second)
    run_id = start(cid).json()["id"]
    job, asked = both(first)
    began = run(run_id)["startedAt"]
    answer(job, preview(job))
    answer_events(first, job=asked)
    answer_events(second, {"id": 1177, "time": began, "level": 1, "provider": "Microsoft-Windows-FailoverClustering", "log": "System",
                           "text": "The Cluster service is shutting down because quorum was lost.", "recordId": 7})
    r = run(run_id)
    assert r["state"] == "failed" and f"{second} lost its quorum" in r["reason"], r["reason"]
    assert jobs(first, "cluster_step") == []


def test_an_unknown_notice():
    for unknown in (str(uuid.uuid4()), "no-uuid"):
        r = requests.post(f"{API_URL}/api/v1/notices/{unknown}/shown", headers=HEADERS, timeout=10, json={"version": "x"})
        assert r.status_code == (404 if unknown == "no-uuid" else 200), r.text
