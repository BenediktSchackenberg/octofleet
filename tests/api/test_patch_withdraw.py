"""Withdraw approval / withdraw exclusion of a catalog update (Operate -> Patches).

Withdrawing an approval sets the entry back to "not approved", cancels the installations of the update
that are still queued (not fetched by the agent) - by catalog ID (deployments) and by KB (Fleet
updates, Patch Explorer, the node page) - lets running ones finish, closes the deployment results of
the cancelled ones, and audits it. A dry run counts what it would stop. Each run uses KB IDs of its own
(catalog approval is global)."""
import os
import random
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}


def api(method, path, expect=200, **kwargs):
    r = requests.request(method, f"{API_URL}/api/v1{path}", headers=HEADERS, timeout=30, **kwargs)
    assert r.status_code == expect, f"{method} {path}: {r.status_code} {r.text}"
    return r.json() if r.content else None


def push(hostname):
    api("POST", "/inventory/full", json={"hostname": hostname, "nodeId": hostname,
                                         "system": {"os": {"name": "Microsoft Windows 11 Pro"}}})
    return api("GET", f"/nodes/{hostname}")["id"]


def catalog_entry(kb):
    return next(p for p in api("GET", "/patches/catalog", params={"search": kb})["items"] if p["kb_id"] == kb)


def node_job(node, kb_ids):
    """A patch installation from the node page (POST /jobs): one job, one instance; its ID"""
    return api("POST", "/jobs", json={"name": "Install", "targetType": "device", "targetId": node,
                                      "commandType": "patch_install", "commandData": {"kb_ids": kb_ids}})["id"]


def instances(job_id):
    return {i["node_id"]: i for i in api("GET", f"/jobs/{job_id}")["instances"]}


def fetch_jobs(hostname):
    """The agent fetches its pending jobs ({"jobs": [...]}): they are queued (running) from then on"""
    return api("GET", f"/jobs/pending/{hostname}")


@pytest.fixture()
def setup():
    """Three Windows nodes with two updates in the catalog: KB_A (withdrawn in the tests) and KB_B.
    a: a deployment of KB_A to n1, n2, n3 (one job, three instances); b: node-page job on n1 with KB_A
    only; c: node-page job on n2 with KB_A and KB_B; d: node-page job on n3 with KB_B only (untouched)."""
    assert API_KEY, "INVENTORY_API_KEY must be set"
    tag = uuid.uuid4().hex[:8]
    kb_a, kb_b = f"KB56{random.randint(10000, 99999)}", f"KB55{random.randint(10000, 99999)}"
    hosts = [f"withdraw-{tag}-{i}" for i in (1, 2, 3)]
    nodes = [push(h) for h in hosts]
    for h in hosts:
        api("POST", "/patches/scan-results", json={"node_id": h, "scan": {"status": "succeeded"}, "patches": [
            {"kb_id": kb_a, "title": f"Withdrawn update ({kb_a})", "severity": "critical", "category": "security"},
            {"kb_id": kb_b, "title": f"Other update ({kb_b})", "severity": "important", "category": "security"}]})
    a, b = catalog_entry(kb_a), catalog_entry(kb_b)
    for entry in (a, b):
        api("PATCH", f"/patches/catalog/{entry['id']}/approve")
    deployment = api("POST", "/patches/deployments", json={"name": f"withdraw-{tag}", "patches": [a["id"]],
                                                            "node_ids": nodes})
    jobs = {"b": node_job(nodes[0], [kb_a]), "c": node_job(nodes[1], [kb_a, kb_b]), "d": node_job(nodes[2], [kb_b])}
    return {"tag": tag, "hosts": hosts, "nodes": nodes, "a": a, "b": b, "kb_a": kb_a, "kb_b": kb_b,
            "deployment": deployment["id"], "jobs": jobs}


def test_dry_run_counts_and_changes_nothing(setup):
    s = setup
    # n3 fetches its jobs: the deployment's instance runs there from now on (job d waits: one installation at a time)
    fetch_jobs(s["hosts"][2])
    r = api("PATCH", f"/patches/catalog/{s['a']['id']}/withdraw-approval", json={"dry_run": True})
    # queued: deployment on n1, n2 + job b + job c; running: the deployment on n3 (job d is KB_B only)
    assert r == {"status": "approved", "dry_run": True, "queued_installs": 4, "with_other_updates": 1,
                 "deployments": 1, "running_installs": 1}, r
    assert catalog_entry(s["kb_a"])["is_approved"] is True
    assert instances(s["jobs"]["b"])[s["nodes"][0]]["status"] == "pending"


def test_withdraw_stops_queued_installs_and_lets_running_ones_finish(setup):
    s = setup
    fetch_jobs(s["hosts"][2])
    r = api("PATCH", f"/patches/catalog/{s['a']['id']}/withdraw-approval", json={})
    assert r == {"status": "not_approved", "changed": True, "queued_installs": 4, "with_other_updates": 1,
                 "deployments": 1, "running_installs": 1}, r
    entry = catalog_entry(s["kb_a"])
    assert entry["is_approved"] is False and entry["is_excluded"] is False
    # by KB: the node-page jobs with KB_A are cancelled - also the one that held KB_B too
    assert instances(s["jobs"]["b"])[s["nodes"][0]]["status"] == "cancelled"
    assert instances(s["jobs"]["c"])[s["nodes"][1]]["status"] == "cancelled"
    assert "withdrawn" in (instances(s["jobs"]["b"])[s["nodes"][0]]["error_message"] or "")
    # untouched: a job without KB_A (it waits: the node installs the deployment's update first, one installation at a time)
    # and the other update's approval
    assert instances(s["jobs"]["d"])[s["nodes"][2]]["status"] == "pending"
    assert catalog_entry(s["kb_b"])["is_approved"] is True
    # the deployment: n1 and n2 cancelled and closed, n3 still running and pending
    dep = api("GET", f"/patches/deployments/{s['deployment']}")
    by_node = {res["node_id"]: res["status"] for res in dep["results"]}
    assert by_node == {s["nodes"][0]: "excluded", s["nodes"][1]: "excluded", s["nodes"][2]: "pending"}, by_node
    assert dep["status"] != "completed"
    # the agent of n1 gets nothing to install any more
    assert [j for j in fetch_jobs(s["hosts"][0])["jobs"] if j.get("command_type") == "patch_install"] == []


def test_withdraw_is_audited(setup):
    s = setup
    api("PATCH", f"/patches/catalog/{s['a']['id']}/withdraw-approval", json={})
    entries = api("GET", "/audit", params={"action": "patch.approval_withdrawn", "resource_id": s["a"]["id"]})["entries"]
    assert len(entries) == 1, entries
    details = entries[0]["details"]
    assert details["kb_id"] == s["kb_a"] and details["queued_installs"] == 5 and details["approved_by"]
    assert entries[0].get("username") or entries[0].get("user_id")


def test_a_deployment_with_nothing_left_is_completed(setup):
    s = setup  # nobody fetched anything: all three deployment instances are queued
    api("PATCH", f"/patches/catalog/{s['a']['id']}/withdraw-approval", json={})
    dep = api("GET", f"/patches/deployments/{s['deployment']}")
    assert {res["status"] for res in dep["results"]} == {"excluded"}
    assert dep["status"] == "completed"


def test_a_second_withdraw_is_a_no_op(setup):
    s = setup
    api("PATCH", f"/patches/catalog/{s['a']['id']}/withdraw-approval", json={})
    r = api("PATCH", f"/patches/catalog/{s['a']['id']}/withdraw-approval", json={})
    assert r["changed"] is False and r["queued_installs"] == 0 and r["status"] == "not_approved"
    entries = api("GET", "/audit", params={"action": "patch.approval_withdrawn", "resource_id": s["a"]["id"]})["entries"]
    assert len(entries) == 1


def test_withdraw_without_a_body(setup):
    r = requests.patch(f"{API_URL}/api/v1/patches/catalog/{setup['a']['id']}/withdraw-approval", headers=HEADERS, timeout=10)
    assert r.status_code == 200 and r.json()["changed"] is True, r.text


def test_a_kb_another_entry_still_approves_keeps_its_installs(setup):
    """Two catalog entries with the same KB: withdrawing one leaves the KB approved, so installs by KB stay"""
    s = setup
    twin = api("POST", "/patches/catalog", json={"kb_id": s["kb_a"], "title": f"Twin ({s['kb_a']})"})
    api("PATCH", f"/patches/catalog/{twin['id']}/approve")
    r = api("PATCH", f"/patches/catalog/{s['a']['id']}/withdraw-approval", json={})
    assert r["queued_installs"] == 3  # only the deployment (by catalog ID); jobs b and c stay
    assert instances(s["jobs"]["b"])[s["nodes"][0]]["status"] == "pending"


@pytest.mark.parametrize("ref", ["00000000-0000-0000-0000-000000000000", "not-a-uuid"])
@pytest.mark.parametrize("action", ["withdraw-approval", "withdraw-exclusion", "approve", "exclude"])
def test_unknown_entry_is_404(ref, action):
    api("PATCH", f"/patches/catalog/{ref}/{action}", 404, json={})


def test_withdraw_approval_of_an_excluded_update_is_409(setup):
    s = setup
    api("PATCH", f"/patches/catalog/{s['b']['id']}/exclude", json={})
    r = api("PATCH", f"/patches/catalog/{s['b']['id']}/withdraw-approval", 409, json={})
    assert r["detail"]["error"] == "excluded"


def test_exclude_stops_queued_installs_and_keeps_installed_entries(setup):
    s = setup
    r = api("PATCH", f"/patches/catalog/{s['b']['id']}/exclude", json={"dry_run": True})
    assert r["dry_run"] is True and r["queued_installs"] == 2  # job c (with KB_A) and job d
    assert catalog_entry(s["kb_b"])["is_excluded"] is False
    r = api("PATCH", f"/patches/catalog/{s['b']['id']}/exclude", json={})
    assert r["changed"] is True and r["queued_installs"] == 2 and r["with_other_updates"] == 1
    assert instances(s["jobs"]["d"])[s["nodes"][2]]["status"] == "cancelled"
    entries = api("GET", "/audit", params={"action": "patch.excluded", "resource_id": s["b"]["id"]})["entries"]
    assert len(entries) == 1 and entries[0]["details"]["was_approved"] is True


def test_withdraw_exclusion_lets_entries_wait_again(setup):
    s = setup
    api("PATCH", f"/patches/catalog/{s['b']['id']}/exclude", json={})
    detail = api("GET", f"/patches/catalog/{s['b']['id']}")
    assert {n["status"] for n in detail["affected_nodes"]} == {"excluded"}
    r = api("PATCH", f"/patches/catalog/{s['b']['id']}/withdraw-exclusion")
    assert r == {"status": "not_approved", "changed": True, "entries_waiting": 3}, r
    entry = catalog_entry(s["kb_b"])
    assert entry["is_excluded"] is False and entry["is_approved"] is False
    detail = api("GET", f"/patches/catalog/{s['b']['id']}")
    assert {n["status"] for n in detail["affected_nodes"]} == {"detected"}
    assert api("PATCH", f"/patches/catalog/{s['b']['id']}/withdraw-exclusion")["changed"] is False
    entries = api("GET", "/audit", params={"action": "patch.exclusion_withdrawn", "resource_id": s["b"]["id"]})["entries"]
    assert len(entries) == 1 and entries[0]["details"]["entries_waiting"] == 3


def test_approve_is_audited(setup):
    s = setup
    entries = api("GET", "/audit", params={"action": "patch.approved", "resource_id": s["a"]["id"]})["entries"]
    assert len(entries) == 1 and entries[0]["details"]["kb_id"] == s["kb_a"]
