"""Patch flow: every install path enforces approval, and a deployment never targets all nodes by
accident. Paths: POST /patches/fleet/install, POST /patches/deployments, POST /patches/explorer/deploy
and patch installations created with POST /jobs (the node page) - Windows and Linux nodes.
Catalog approval is global: each run uses KB IDs of its own; the Linux rule is limited to a release
of its own per run and deleted afterwards."""
import json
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


def push(hostname, body):
    api("POST", "/inventory/full", json={"hostname": hostname, "nodeId": hostname, **body})
    return api("GET", f"/nodes/{hostname}")["id"]


def catalog_id(kb):
    return next(p["id"] for p in api("GET", "/patches/catalog", params={"search": kb})["items"] if p["kb_id"] == kb)


@pytest.fixture(scope="module")
def fleet():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    tag = uuid.uuid4().hex[:8]
    ok_kb, new_kb = f"KB58{random.randint(10000, 99999)}", f"KB57{random.randint(10000, 99999)}"
    win_host = f"flow-win-{tag}"
    win = push(win_host, {"system": {"os": {"name": "Microsoft Windows Server 2025 Standard"}}})
    api("POST", "/patches/scan-results", json={"node_id": win_host, "scan": {"status": "succeeded"}, "patches": [
        {"kb_id": ok_kb, "title": f"Approved update ({ok_kb})", "severity": "critical", "category": "security"},
        {"kb_id": new_kb, "title": f"New update ({new_kb})", "severity": "critical", "category": "security"}]})
    api("PATCH", f"/patches/catalog/{catalog_id(ok_kb)}/approve")
    release = {"id": f"flow{tag}", "versionId": "1"}
    linux = push(f"flow-linux-{tag}", {"system": {"os": {"name": "Ubuntu 26.04 LTS"}}, "updates": {
        "packageManager": "apt", "totalUpdates": 2, "release": release, "updates": [
            {"name": "openssl", "newVersion": "3.5.1-1", "arch": "amd64", "installedVersion": "3.5.0-1",
             "repository": "flow-security", "security": True},
            {"name": "curl", "newVersion": "8.14.1-2", "arch": "amd64", "installedVersion": "8.14.1-1",
             "repository": "flow-updates", "security": False}]}})
    group = api("POST", "/groups", json={"name": f"flow-{tag}"})["group"]["id"]
    api("POST", f"/groups/{group}/members", json={"nodeIds": [win, linux]})
    ring = api("POST", "/patches/rings", json={"name": f"flow-ring-{tag}", "node_group_id": group})["id"]
    no_group = api("POST", "/patches/rings", json={"name": f"flow-nogroup-{tag}"})["id"]
    ctx = {"tag": tag, "win": win, "linux": linux, "ok_kb": ok_kb, "new_kb": new_kb, "ring": ring,
           "no_group": no_group, "group": group, "release": f"flow{tag}:*", "rules": []}
    yield ctx
    for rule in ctx["rules"]:
        requests.delete(f"{API_URL}/api/v1/patches/linux-rules/{rule}", headers=HEADERS, timeout=10)
    for r in (ring, no_group):  # the ring with deployments stays (409)
        requests.delete(f"{API_URL}/api/v1/patches/rings/{r}", headers=HEADERS, timeout=10)
    requests.delete(f"{API_URL}/api/v1/groups/{group}?confirm=true", headers=HEADERS, timeout=10)


def node_job(node, data, expect=200):
    return api("POST", "/jobs", expect, json={"name": "Install", "targetType": "device", "targetId": node,
                                               "commandType": "patch_install", "commandData": data})


def job_data(job_id):
    data = api("GET", f"/jobs/{job_id}")["command_data"]
    return json.loads(data) if isinstance(data, str) else data


# -- the node page (POST /jobs) -------------------------------------------------------------------

def test_node_page_refuses_unapproved_windows_updates(fleet):
    body = node_job(fleet["win"], {"kb_ids": [fleet["ok_kb"], fleet["new_kb"]]}, expect=409)
    assert body["detail"]["unapproved"] == [fleet["new_kb"]]
    assert fleet["new_kb"] in body["detail"]["message"]


def test_node_page_installs_approved_windows_updates(fleet):
    created = node_job(fleet["win"], {"kb_ids": [fleet["ok_kb"]], "timeout": 1800})
    assert created["instances"] == 1
    assert job_data(created["id"])["kb_ids"] == [fleet["ok_kb"]]
    api("DELETE", f"/jobs/{created['id']}")


def test_the_refusal_names_where_updates_are_approved(fleet):
    body = node_job(fleet["win"], {"kb_ids": [fleet["new_kb"]]}, expect=409)
    assert body["detail"]["approve_page"] == "/patches"
    assert "Operate -> Patches" in body["detail"]["message"]


def test_node_page_approves_for_one_node_and_audits_it(fleet):
    """A user who may approve (the admin here) installs an unapproved update on ONE node: the job is
    created and the approval is in the audit log - the catalog stays as it was."""
    created = node_job(fleet["win"], {"kb_ids": [fleet["ok_kb"], fleet["new_kb"]], "approveForNode": True})
    try:
        assert created["instances"] == 1
        data = job_data(created["id"])
        assert data["kb_ids"] == [fleet["ok_kb"], fleet["new_kb"]] and "approveForNode" not in data
        entries = api("GET", "/audit", params={"action": "patch.approved_for_node", "resource_id": fleet["win"]})["entries"]
        mine = [e for e in entries if (e.get("details") or {}).get("job_id") == created["id"]]
        assert len(mine) == 1 and mine[0]["details"]["updates"] == [fleet["new_kb"]]
        # one node only: the catalog still does not approve it for anything else
        node_job(fleet["win"], {"kb_ids": [fleet["new_kb"]]}, expect=409)
        # the Updates tab reads it back: who approved, how many, the installation's state
        approval = api("GET", f"/patches/node-approval/{fleet['win']}")["approval"]
        assert approval["job_id"] == created["id"] and approval["count"] == 1 and approval["by"]
        assert approval["updates"] == [fleet["new_kb"]]
        assert approval["status"] in ("pending", "queued", "running")
    finally:
        api("DELETE", f"/jobs/{created['id']}")


def test_node_approval_of_an_unknown_node_is_404(fleet):
    api("GET", f"/patches/node-approval/{uuid.uuid4()}", 404)
    api("GET", "/patches/node-approval/no-such-node", 404)


def test_approval_for_a_node_needs_one_node(fleet):
    api("POST", "/jobs", 400, json={"name": "Install", "targetType": "all", "commandType": "patch_install",
                                    "commandData": {"kb_ids": [fleet["new_kb"]], "approveForNode": True}})


def test_node_page_linux_needs_an_approval_rule(fleet):
    # no rule covers this run's release: nothing is approved
    assert node_job(fleet["linux"], {"all": True}, expect=409)["detail"]["error"] == "not_approved"
    assert node_job(fleet["linux"], {"packages": ["openssl"]}, expect=409)["detail"]["unapproved"] == ["openssl"]
    rule = api("POST", "/patches/linux-rules", 201, json={
        "name": f"flow {fleet['tag']}", "enabled": True, "releases": [fleet["release"]], "packages": ["openssl"]})["id"]
    fleet["rules"].append(rule)
    # openssl approved, curl not: "all" installs exactly the approved version, curl alone is refused
    created = node_job(fleet["linux"], {"all": True, "timeout": 3600})
    assert job_data(created["id"])["packages"] == [{"name": "openssl", "version": "3.5.1-1"}]
    assert "all" not in job_data(created["id"])
    api("DELETE", f"/jobs/{created['id']}")
    assert node_job(fleet["linux"], {"packages": ["curl"]}, expect=409)["detail"]["unapproved"] == ["curl"]
    # a newer version than the approved one is not approved
    assert node_job(fleet["linux"], {"packages": [{"name": "openssl", "version": "9.9"}]}, expect=409)


def test_jobs_bad_input_is_4xx_not_500(fleet):
    # Device targets also accept agent IDs and hostnames, so an unknown string is a 404.
    node_job("not-a-uuid", {"kb_ids": [fleet["ok_kb"]]}, expect=404)
    node_job(str(uuid.uuid4()), {"kb_ids": [fleet["ok_kb"]]}, expect=404)
    node_job(fleet["win"], {"kb_ids": "KB1"}, expect=400)
    node_job(fleet["win"], {}, expect=400)
    node_job(fleet["linux"], {"all": True, "packages": ["openssl"]}, expect=400)


# -- POST /patches/deployments --------------------------------------------------------------------

def deploy(fleet, expect=200, **target):
    return api("POST", "/patches/deployments", expect, json={
        "name": f"flow {fleet['tag']}", "patches": [catalog_id(fleet["ok_kb"])], **target})


def test_deployment_without_target_is_400(fleet):
    assert "all_nodes" in deploy(fleet, 400)["detail"]
    assert "all_nodes" in deploy(fleet, 400, ring_id=None)["detail"]


def test_deployment_ring_without_group_is_400(fleet):
    assert "has no group" in deploy(fleet, 400, ring_id=fleet["no_group"])["detail"]


def test_deployment_to_a_ring_reaches_its_windows_nodes(fleet):
    created = deploy(fleet, ring_id=fleet["ring"])
    assert (created["node_count"], created["skipped"]) == (1, 1)  # the Linux member is skipped
    detail = api("GET", f"/patches/deployments/{created['id']}")
    assert {r["node_id"] for r in detail["results"]} == {fleet["win"]}  # the node's UUID, never its agent ID
    assert detail["results"][0]["hostname"].startswith("flow-win-")


def test_ring_with_deployments_is_kept_409(fleet):
    deploy(fleet, ring_id=fleet["ring"])
    assert "deployment" in api("DELETE", f"/patches/rings/{fleet['ring']}", 409)["detail"]
    api("DELETE", "/patches/rings/not-a-ring", 400)


def test_deployment_refuses_unapproved_patches(fleet):
    body = api("POST", "/patches/deployments", 409, json={
        "name": "x", "patches": [catalog_id(fleet["new_kb"])], "ring_id": fleet["ring"]})
    assert body["detail"]["unapproved"] == [fleet["new_kb"]]


def test_deployment_to_all_nodes_only_when_confirmed(fleet):
    dry = deploy(fleet, all_nodes=True, dry_run=True)
    assert dry["node_count"] >= 1 and dry["dry_run"] is True
    deploy(fleet, 400, all_nodes=True)  # no confirmed count
    deploy(fleet, 409, all_nodes=True, expected_node_count=dry["node_count"] + 1)  # not what was confirmed


# -- POST /patches/explorer/deploy ----------------------------------------------------------------

def test_explorer_refuses_unapproved_updates(fleet):
    software = api("GET", f"/patches/explorer/node/{fleet['win']}/software")["software"]
    new = next(s for s in software if s.get("kb_id") == fleet["new_kb"])
    body = api("POST", "/patches/explorer/deploy", 409, json={"updates": [
        {"node_id": fleet["win"], "update_id": new["id"], "kb_id": fleet["ok_kb"]}]})
    assert body["detail"]["unapproved"] == [fleet["new_kb"]]


def test_explorer_installs_approved_updates(fleet):
    software = api("GET", f"/patches/explorer/node/{fleet['win']}/software")["software"]
    ok = next(s for s in software if s.get("kb_id") == fleet["ok_kb"])
    created = api("POST", "/patches/explorer/deploy", json={"updates": [{"node_id": fleet["win"], "update_id": ok["id"]}]})
    assert job_data(created["job_ids"][0])["kb_ids"] == [fleet["ok_kb"]]
    status = api("GET", f"/patches/explorer/deployment-status/{created['deployment_id']}")
    assert [r["node_id"] for r in status["results"]] == [fleet["win"]]


def test_explorer_bad_node_is_400(fleet):
    api("POST", "/patches/explorer/deploy", 400, json={"updates": [{"node_id": "flow-win", "update_id": "x"}]})


# -- POST /patches/fleet/install (already approval-only; unchanged) -------------------------------

def test_fleet_install_only_installs_approved(fleet):
    out = api("POST", "/patches/fleet/install", json={"node_ids": [fleet["win"]]})
    if out["jobs"]:  # skipped as busy when an earlier test's job still counts as running
        assert job_data(out["jobs"][0]["job_id"])["kb_ids"] == [fleet["ok_kb"]]


# -- who: the signed-in user, never "system" ------------------------------------------------------

ADMIN = os.getenv("TEST_USERNAME", "admin")


def test_a_deployment_and_its_job_name_the_signed_in_user(fleet):
    """The deployment routes read the user from the auth dependency; they read request.state.user before, which
    nothing sets, so every deployment and its job said created_by "system" (lab 2026-12-21)."""
    created = deploy(fleet, ring_id=fleet["ring"])
    detail = api("GET", f"/patches/deployments/{created['id']}")
    assert detail["created_by"] == ADMIN


def test_an_explorer_install_names_the_signed_in_user(fleet):
    software = api("GET", f"/patches/explorer/node/{fleet['win']}/software")["software"]
    ok = next(s for s in software if s.get("kb_id") == fleet["ok_kb"])
    created = api("POST", "/patches/explorer/deploy", json={"updates": [{"node_id": fleet["win"], "update_id": ok["id"]}]})
    assert api("GET", f"/jobs/{created['job_ids'][0]}")["created_by"] == ADMIN
