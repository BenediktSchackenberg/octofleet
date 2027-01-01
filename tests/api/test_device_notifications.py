"""Device notifications: the settings routes for the fleet, a group and a node (fleet -> group -> node with the
origin of each value), the policy a reboot job and a patch installation carry at the poll, and the agent's
restart reports - a postpone shows on the node page's reboot state with the new time."""
import json
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
TOKEN = os.getenv("TEST_ADMIN_TOKEN", "")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
AGENT = {"X-API-Key": API_KEY or "", "Content-Type": "application/json"}
BASE = f"{API_URL}/api/v1/settings/device-notifications"


def put(path, settings, headers=HEADERS):
    return requests.put(f"{BASE}{path}", headers=headers, json={"settings": settings}, timeout=10)


def get(path):
    r = requests.get(f"{BASE}{path}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def fleet_restored():
    before = get("")["settings"]
    yield
    assert put("", before).status_code == 200


@pytest.fixture
def node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    host = f"dn-win-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": host, "nodeId": host, "system": {"os": {"name": "Microsoft Windows 11 Pro"}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{host}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return host, r.json()["id"]


@pytest.fixture
def group(node):
    r = requests.post(f"{API_URL}/api/v1/groups", headers=HEADERS, timeout=10, json={"name": f"dn-{uuid.uuid4().hex[:8]}"})
    assert r.status_code in (200, 201), r.text
    group = r.json()["group"]
    r = requests.post(f"{API_URL}/api/v1/groups/{group['id']}/members", headers=HEADERS, timeout=10, json={"nodeIds": [node[1]]})
    assert r.status_code in (200, 201), r.text
    yield group
    requests.delete(f"{API_URL}/api/v1/groups/{group['id']}?confirm=true", headers=HEADERS, timeout=10)


def pending_payload(host, job_id):
    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{host}", headers=AGENT, timeout=10)
    assert r.status_code == 200, r.text
    job = next(j for j in r.json()["jobs"] if j["jobId"] == job_id)
    return job, json.loads(job["commandPayload"])


def test_fleet_settings_validated_and_audited(fleet_restored):
    answer = get("")
    assert answer["defaults"]["postpone_steps"] == [15, 30, 60, 240, 480]
    assert answer["defaults"]["final_countdown_minutes"] == 15
    for bad in ({"max_postpones": 21}, {"deadline_hours": 0}, {"postpone_steps": [10]}, {"unknown": True},
                {"enabled": "yes"}, {"restart_text": "x" * 301}):
        r = put("", bad)
        assert r.status_code == 400, (bad, r.text)
    r = put("", {"max_postpones": 2, "restart_text": "Please save your work"})
    assert r.status_code == 200, r.text
    assert r.json()["settings"] == {"max_postpones": 2, "restart_text": "Please save your work"}
    assert get("")["settings"]["max_postpones"] == 2
    audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, params={"action": "settings.device_notifications", "limit": 5},
                         timeout=10)
    assert audit.status_code == 200, audit.text
    assert "settings.device_notifications" in audit.text


def test_agent_key_cannot_change_settings():
    assert put("", {"enabled": False}, headers=AGENT).status_code in (401, 403)


def test_node_effective_with_origin_fleet_group_node(fleet_restored, node, group):
    host, node_uuid = node
    assert put("", {"max_postpones": 5, "deadline_hours": 48, "restart_show": False}).status_code == 200
    r = put(f"/groups/{group['id']}", {"deadline_hours": 12})
    assert r.status_code == 200, r.text
    r = put(f"/nodes/{node_uuid}", {"max_postpones": 1})
    assert r.status_code == 200, r.text
    eff = r.json()["effective"]
    assert eff["values"]["max_postpones"] == 1 and eff["origins"]["max_postpones"]["source"] == "node"
    assert eff["values"]["deadline_hours"] == 12 and eff["origins"]["deadline_hours"] == {
        "source": "group", "group": {"id": group["id"], "name": group["name"]}}
    assert eff["values"]["restart_show"] is False and eff["origins"]["restart_show"]["source"] == "fleet"
    assert eff["origins"]["final_countdown_minutes"]["source"] == "default"
    # the policy as the agent gets it: the restart toast hidden, the deadline kept
    agent = get(f"/nodes/{host}")["agent"]
    assert agent["restart"]["show"] is False and agent["deadline_hours"] == 12 and agent["max_postpones"] == 1

    listed = get("/groups")["groups"]
    assert any(g["id"] == group["id"] and g["settings"] == {"deadline_hours": 12} for g in listed)
    assert get(f"/groups/{group['id']}")["inherited"]["values"]["deadline_hours"] == 48

    # clearing the node's own fields: the group decides again
    r = put(f"/nodes/{node_uuid}", {})
    assert r.status_code == 200 and r.json()["effective"]["origins"]["max_postpones"]["source"] == "fleet"


def test_group_levels_parent_source_and_delete(fleet_restored):
    """A sub-group inherits from its parent group before the fleet (`inherited` and `effective` name the deciding
    group); DELETE removes the group's own fields (audited), and it inherits again"""
    stamp = uuid.uuid4().hex[:8]
    parent = requests.post(f"{API_URL}/api/v1/groups", headers=HEADERS, timeout=10, json={"name": f"dn-parent-{stamp}"}).json()["group"]
    child = requests.post(f"{API_URL}/api/v1/groups", headers=HEADERS, timeout=10,
                          json={"name": f"dn-child-{stamp}", "parentId": parent["id"]}).json()["group"]
    try:
        assert put("", {"enabled": False, "deadline_hours": 48}).status_code == 200
        answer = get(f"/groups/{child['id']}")
        assert answer["own"] is False and answer["settings"] == {}
        assert answer["effective"]["origins"]["enabled"] == {"source": "fleet", "group": None}
        assert answer["effective"]["values"]["enabled"] is False

        assert put(f"/groups/{parent['id']}", {"enabled": True}).status_code == 200
        answer = get(f"/groups/{child['id']}")
        assert answer["inherited"]["values"]["enabled"] is True
        assert answer["inherited"]["origins"]["enabled"] == {"source": "group", "group": {"id": parent["id"], "name": parent["name"]}}
        assert answer["inherited"]["origins"]["deadline_hours"]["source"] == "fleet"

        assert put(f"/groups/{child['id']}", {"deadline_hours": 6}).status_code == 200
        answer = get(f"/groups/{child['id']}")
        assert answer["own"] is True and answer["settings"] == {"deadline_hours": 6}
        assert answer["effective"]["values"]["deadline_hours"] == 6
        assert answer["effective"]["origins"]["deadline_hours"] == {"source": "group", "group": {"id": child["id"], "name": child["name"]}}
        assert answer["effective"]["origins"]["enabled"]["group"]["id"] == parent["id"]

        # DELETE: the own fields go (audited with before/after), the answer is the GET's
        r = requests.delete(f"{BASE}/groups/{child['id']}", headers=HEADERS, timeout=10)
        assert r.status_code == 200, r.text
        assert r.json()["own"] is False and r.json()["settings"] == {}
        assert r.json()["effective"]["origins"]["deadline_hours"]["source"] == "fleet"
        assert child["id"] not in {g["id"] for g in get("/groups")["groups"]}
        audit = requests.get(f"{API_URL}/api/v1/audit-log", headers=HEADERS, timeout=10,
                             params={"action": "settings.device_notifications", "resource_id": child["id"]}).json()
        rows = audit.get("entries", audit.get("items", audit)) if isinstance(audit, dict) else audit
        details = [json.loads(e["details"]) if isinstance(e.get("details"), str) else (e.get("details") or {}) for e in rows]
        assert any(d.get("before") == {"deadline_hours": 6} and d.get("after") == {} for d in details), rows
        # nothing left to remove: still 200; unknown and malformed groups as for PUT
        assert requests.delete(f"{BASE}/groups/{child['id']}", headers=HEADERS, timeout=10).status_code == 200
        assert requests.delete(f"{BASE}/groups/{uuid.uuid4()}", headers=HEADERS, timeout=10).status_code == 404
        assert requests.delete(f"{BASE}/groups/not-a-uuid", headers=HEADERS, timeout=10).status_code == 400
        assert requests.delete(f"{BASE}/groups/{parent['id']}", headers=AGENT, timeout=10).status_code in (401, 403)
    finally:
        for g in (child, parent):
            requests.delete(f"{API_URL}/api/v1/groups/{g['id']}?confirm=true", headers=HEADERS, timeout=10)


def test_unknown_group_and_node():
    assert put(f"/groups/{uuid.uuid4()}", {}).status_code == 404
    assert put("/groups/not-a-uuid", {}).status_code == 400
    assert requests.get(f"{BASE}/nodes/no-such-node-{uuid.uuid4().hex[:6]}", headers=HEADERS, timeout=10).status_code == 404


def test_reboot_job_carries_the_policy_and_postpone_shows_on_the_node(node):
    host, node_uuid = node
    assert put(f"/nodes/{node_uuid}", {"max_postpones": 2, "postpone_steps": [30, 60]}).status_code == 200
    r = requests.post(f"{API_URL}/api/v1/nodes/reboot", headers=HEADERS, timeout=30,
                      json={"node_ids": [node_uuid], "when": "in", "minutes": 120})
    assert r.status_code == 200, r.text
    job_id = r.json()["jobs"][0]["job_id"]
    job, payload = pending_payload(host, job_id)
    assert payload["notifications"]["max_postpones"] == 2
    assert payload["notifications"]["postpone_steps"] == [30, 60]
    assert payload["notifications"]["restart"]["show"] is True
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{job['instanceId']}/result", headers=AGENT, timeout=10,
                      json={"success": True, "status": "success", "exitCode": 0, "stdout": "Reboot planned"})
    assert r.status_code == 200, r.text

    now = datetime.now(timezone.utc)
    planned, new_at, deadline = now + timedelta(hours=2), now + timedelta(hours=3), now + timedelta(hours=26)
    report = {"state": "postponed", "job_id": job_id, "planned_at": planned.isoformat(), "restart_at": new_at.isoformat(),
              "deadline": deadline.isoformat(), "postpones_used": 1, "postpones_max": 2, "postponed_by": "CONTOSO\\anna",
              "postponed_at": now.isoformat()}
    # the route is the agent's: a user token alone is not needed, the agent key is
    r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json=report, timeout=10)
    assert r.status_code == 200, r.text
    state = requests.get(f"{API_URL}/api/v1/nodes/{node_uuid}/reboot", headers=HEADERS, timeout=10).json()["reboot"]
    assert state["state"] == "restarting" and state["job_id"] == job_id
    assert datetime.fromisoformat(state["restart_at"]) == new_at.replace(microsecond=new_at.microsecond)
    assert state["postpone"]["by"] == "CONTOSO\\anna"
    assert (state["postpone"]["used"], state["postpone"]["max"]) == (1, 2)

    # a cancel from the console still works on a restart the agent holds
    r = requests.post(f"{API_URL}/api/v1/nodes/reboot", headers=HEADERS, timeout=30,
                      json={"node_ids": [node_uuid], "action": "cancel"})
    assert r.status_code == 200 and len(r.json()["jobs"]) == 1, r.text
    _, cancel_payload = pending_payload(host, r.json()["jobs"][0]["job_id"])
    # no policy with a cancel; who created it, for the agent's "withdrawn by" log line
    assert cancel_payload["action"] == "cancel" and "notifications" not in cancel_payload, cancel_payload
    assert cancel_payload.get("requested_by"), cancel_payload
    # the cancel has not reached the agent: the restart it holds stays visible
    state = requests.get(f"{API_URL}/api/v1/nodes/{node_uuid}/reboot", headers=HEADERS, timeout=10).json()["reboot"]
    assert state and state["state"] == "restarting" and state["postpone"]["by"] == "CONTOSO\\anna", state
    r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json={"state": "cancelled", "job_id": job_id}, timeout=10)
    assert r.status_code == 200, r.text
    # the agent confirmed the cancel: gone
    assert requests.get(f"{API_URL}/api/v1/nodes/{node_uuid}/reboot", headers=HEADERS, timeout=10).json()["reboot"] is None


def test_installation_restart_without_reboot_job_shows_and_can_be_cancelled(node):
    host, node_uuid = node
    install_job = str(uuid.uuid4())
    at = datetime.now(timezone.utc) + timedelta(hours=1)
    r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, timeout=10,
                      json={"state": "planned", "job_id": install_job, "planned_at": at.isoformat(), "restart_at": at.isoformat(),
                            "deadline": (at + timedelta(hours=24)).isoformat(), "postpones_used": 0, "postpones_max": 3})
    assert r.status_code == 200, r.text
    state = requests.get(f"{API_URL}/api/v1/nodes/{node_uuid}/reboot", headers=HEADERS, timeout=10).json()["reboot"]
    # `source` (-196): the install job is unknown to this server (no job row), so it counts as a reboot
    assert state == {"state": "restarting", "job_id": install_job, "restart_at": state["restart_at"], "source": "reboot",
                     # the forced time and why (none given: the plain deadline)
                     "deadline": state["deadline"], "deadline_reason": None}
    assert datetime.fromisoformat(state["deadline"]) == at + timedelta(hours=24)
    r = requests.post(f"{API_URL}/api/v1/nodes/reboot", headers=HEADERS, timeout=30,
                      json={"node_ids": [node_uuid], "action": "cancel"})
    assert r.status_code == 200 and len(r.json()["jobs"]) == 1, r.text


def test_restart_report_from_the_windows_agent_id():
    """The Windows agent reports as "win-<hostname in lower case>", the node is stored in upper case"""
    host = f"DN-UP-{uuid.uuid4().hex[:8].upper()}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": host, "nodeId": host, "system": {"os": {"name": "Microsoft Windows 11 Pro"}}})
    assert r.status_code == 200, r.text
    node_uuid = requests.get(f"{API_URL}/api/v1/nodes/{host}", headers=HEADERS, timeout=10).json()["id"]
    at = datetime.now(timezone.utc) + timedelta(hours=1)
    r = requests.post(f"{API_URL}/api/v1/agent/restart/win-{host.lower()}", headers=AGENT, timeout=10,
                      json={"state": "planned", "job_id": None, "planned_at": at.isoformat(), "restart_at": at.isoformat(),
                            "deadline": (at + timedelta(hours=24)).isoformat(), "postpones_used": 0, "postpones_max": 3})
    assert r.status_code == 200, r.text
    state = requests.get(f"{API_URL}/api/v1/nodes/{node_uuid}/reboot", headers=HEADERS, timeout=10).json()["reboot"]
    assert state["state"] == "restarting", state


def test_failed_restart_shows_on_the_node_until_a_cancel(node):
    """Windows refused the restart (error 1191 and shutdown.exe after it): the agent reports `failed` with the error and
    its code; the node page keeps the planned restart and adds the failure - also after the restart time, while the
    node keeps reporting - until the agent reports a new plan or a cancel."""
    host, node_uuid = node
    r = requests.post(f"{API_URL}/api/v1/nodes/reboot", headers=HEADERS, timeout=30,
                      json={"node_ids": [node_uuid], "when": "in", "minutes": 2})
    assert r.status_code == 200, r.text
    job_id = r.json()["jobs"][0]["job_id"]
    now = datetime.now(timezone.utc)
    at = now - timedelta(hours=2)   # long past: a planned restart would no longer show, a failed one does
    failed = {"state": "failed", "job_id": job_id, "planned_at": at.isoformat(), "restart_at": at.isoformat(),
              "deadline": (at + timedelta(hours=72)).isoformat(), "postpones_used": 0, "postpones_max": 3,
              "error": "The system shutdown cannot be initiated because there are other users logged on.; shutdown.exe: error 1191",
              "error_code": 1191, "failed_at": (at + timedelta(seconds=2)).isoformat()}
    r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json=failed, timeout=10)
    assert r.status_code == 200, r.text
    state = requests.get(f"{API_URL}/api/v1/nodes/{node_uuid}/reboot", headers=HEADERS, timeout=10).json()["reboot"]
    assert state["state"] == "restarting" and state["job_id"] == job_id, state
    assert state["failed"]["code"] == 1191 and "other users" in state["failed"]["error"], state
    assert datetime.fromisoformat(state["failed"]["at"]) == at + timedelta(seconds=2)

    # an older agent's states and bad values: refused
    for bad in ({**failed, "error_code": "1191"}, {**failed, "restart_at": None},
                {"state": "planned", "restart_at": now.isoformat(), "error": "x"}):
        r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json=bad, timeout=10)
        assert r.status_code == 400, (bad, r.text)

    # a new plan replaces the failure
    later = now + timedelta(hours=1)
    r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, timeout=10,
                      json={"state": "planned", "job_id": job_id, "planned_at": later.isoformat(), "restart_at": later.isoformat(),
                            "deadline": (later + timedelta(hours=72)).isoformat(), "postpones_used": 0, "postpones_max": 3,
                            "error": None, "error_code": None})
    assert r.status_code == 200, r.text
    state = requests.get(f"{API_URL}/api/v1/nodes/{node_uuid}/reboot", headers=HEADERS, timeout=10).json()["reboot"]
    assert state["state"] == "restarting" and "failed" not in state, state

    # failed again, then cancelled by the agent: gone
    assert requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json=failed, timeout=10).status_code == 200
    r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json={"state": "cancelled", "job_id": job_id}, timeout=10)
    assert r.status_code == 200, r.text
    assert requests.get(f"{API_URL}/api/v1/nodes/{node_uuid}/reboot", headers=HEADERS, timeout=10).json()["reboot"] is None


def test_patch_install_carries_the_policy_only_when_it_may_restart(node):
    host, node_uuid = node
    # an update the node's search found, approved: installations name only approved updates
    kb = f"KB{uuid.uuid4().int % 9000000 + 1000000}"
    update = {"kb_id": kb, "title": f"2026-12 Cumulative Update ({kb})", "category": "security", "severity": "Critical",
              "update_id": str(uuid.uuid4())}
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=AGENT, timeout=10, json={
        "node_id": host, "scan": {"status": "succeeded", "source": "wsus"}, "patches": [update]})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/patches/catalog", headers=HEADERS, params={"search": kb}, timeout=10)
    entry = next(p for p in r.json()["items"] if p["kb_id"] == kb)
    assert requests.patch(f"{API_URL}/api/v1/patches/catalog/{entry['id']}/approve", headers=HEADERS, timeout=10).status_code == 200
    ids = {}
    for policy in ("force", "no_reboot"):
        r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
            "name": f"install {policy}", "targetType": "device", "targetId": node_uuid, "commandType": "patch_install",
            "commandData": {"kb_ids": [kb], "reboot_policy": policy}})
        assert r.status_code == 200, r.text
        ids[policy] = r.json()["id"]
    payloads = {}
    for _ in ids:  # a node gets one Windows Update installation at a time: the next one when the first has ended
        r = requests.get(f"{API_URL}/api/v1/jobs/pending/{host}", headers=AGENT, timeout=10)
        job, = [j for j in r.json()["jobs"] if j["jobId"] in ids.values()]
        payloads[job["jobId"]] = json.loads(job["commandPayload"])
        done = {"installed": [kb], "failed": [], "outcomes": {kb: {"outcome": "installed"}}}
        r = requests.post(f"{API_URL}/api/v1/jobs/instances/{job['instanceId']}/result", headers=AGENT, timeout=10,
                          json={"success": True, "exitCode": 0, "stdout": json.dumps(done)})
        assert r.status_code == 200, r.text
    assert payloads[ids["force"]]["notifications"]["final_countdown_minutes"] == 15
    assert "notifications" not in payloads[ids["no_reboot"]]


def test_restart_report_validation(node):
    host, _ = node
    for bad in ({"state": "maybe"}, {"state": "planned"}, {"state": "postponed", "restart_at": "soon"},
                {"state": "cancelled", "job_id": "x"}):
        r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json=bad, timeout=10)
        assert r.status_code == 400, (bad, r.text)
    r = requests.post(f"{API_URL}/api/v1/agent/restart/no-such-node-{uuid.uuid4().hex[:6]}", headers=AGENT,
                      json={"state": "restarted"}, timeout=10)
    assert r.status_code == 404


def test_user_cancel_setting_and_restart_left_to_the_user(fleet_restored, node):
    """Users may cancel the restart (default on, 72 h deadline by default): the policy carries it; the agent's
    report "left to the user" shows the restart at the deadline, never later."""
    host, node_uuid = node
    defaults = get("")["defaults"]
    assert defaults["user_cancel"] is True and defaults["deadline_hours"] == 72
    for bad in ({"user_cancel": "yes"}, {"user_cancel": 1}):
        assert put("", bad).status_code == 400, bad
    assert put("", {"user_cancel": False}).status_code == 200
    r = put(f"/nodes/{node_uuid}", {"user_cancel": True})
    assert r.status_code == 200, r.text
    eff = r.json()["effective"]
    assert eff["values"]["user_cancel"] is True and eff["origins"]["user_cancel"]["source"] == "node"
    assert r.json()["agent"]["user_cancel"] is True
    assert put(f"/nodes/{node_uuid}", {}).status_code == 200
    assert get(f"/nodes/{host}")["agent"]["user_cancel"] is False

    now = datetime.now(timezone.utc)
    planned, deadline = now + timedelta(hours=1), now + timedelta(hours=73)
    report = {"state": "postponed", "job_id": None, "planned_at": planned.isoformat(),
              # past the deadline: shown at the deadline
              "restart_at": (deadline + timedelta(hours=5)).isoformat(), "deadline": deadline.isoformat(),
              "postpones_used": 0, "postpones_max": 3, "postponed_by": "CONTOSO\\anna", "postponed_at": now.isoformat(),
              "left_to_user": True}
    r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json=report, timeout=10)
    assert r.status_code == 200, r.text
    state = requests.get(f"{API_URL}/api/v1/nodes/{node_uuid}/reboot", headers=HEADERS, timeout=10).json()["reboot"]
    assert state["state"] == "restarting", state
    assert datetime.fromisoformat(state["restart_at"]) == deadline
    assert state["postpone"]["left_to_user"] is True and state["postpone"]["by"] == "CONTOSO\\anna"
    # the flag belongs to a postpone only
    bad = {**report, "state": "planned"}
    r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json=bad, timeout=10)
    assert r.status_code == 400, r.text


def test_agent_checks_a_kept_restart_plan(node):
    """GET /api/v1/agent/restart/{node}?job_id=: the agent asks before it resumes a plan it kept over a service restart
    or an update - current, superseded by a newer reboot job, cancelled, unknown; 404 for an unknown node."""
    host, node_uuid = node

    def check(job_id, node_ref=host):
        return requests.get(f"{API_URL}/api/v1/agent/restart/{node_ref}", headers=AGENT, params={"job_id": job_id}, timeout=10)

    def reboot(minutes):
        r = requests.post(f"{API_URL}/api/v1/nodes/reboot", headers=HEADERS, timeout=30,
                          json={"node_ids": [node_uuid], "when": "in", "minutes": minutes})
        assert r.status_code == 200 and r.json()["jobs"], r.text
        job_id = r.json()["jobs"][0]["job_id"]
        job, payload = pending_payload(host, job_id)
        r = requests.post(f"{API_URL}/api/v1/jobs/instances/{job['instanceId']}/result", headers=AGENT, timeout=10,
                          json={"success": True, "status": "success", "exitCode": 0, "stdout": "Reboot planned"})
        assert r.status_code == 200, r.text
        return job_id, payload

    first, payload = reboot(120)
    # who created the job, for the restart's event log comment (event 1074)
    assert payload.get("requested_by"), payload
    r = check(first)
    assert r.status_code == 200, r.text
    assert r.json() == {"job_id": first, "status": "current", "current_job_id": first}

    second, _ = reboot(240)
    assert check(first).json()["status"] == "superseded"
    assert check(second).json()["status"] == "current"

    r = requests.post(f"{API_URL}/api/v1/nodes/reboot", headers=HEADERS, timeout=30, json={"node_ids": [node_uuid], "action": "cancel"})
    assert r.status_code == 200 and r.json()["jobs"], r.text
    assert check(second).json()["status"] == "cancelled"
    assert check(str(uuid.uuid4())).json()["status"] == "unknown"
    assert check("not-a-job").json()["status"] == "unknown"
    assert check(first, node_ref=f"no-such-node-{uuid.uuid4().hex[:8]}").status_code == 404
    # the agent's report of the dropped plan says why
    r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, timeout=10,
                      json={"state": "cancelled", "job_id": second, "reason": "cancelled on the server"})
    assert r.status_code == 200, r.text


def test_deadline_mode_sends_the_nodes_maintenance_windows(node, group):
    """deadline_mode maintenance_window: the node's windows (its own and its group's, not another node's) go with the
    policy - resolved in one statement; none: an empty list (the agent restarts at the deadline)."""
    host, node_uuid = node
    assert put(f"/nodes/{node_uuid}", {"deadline_mode": "weekend"}).status_code == 400
    assert put(f"/nodes/{node_uuid}", {"deadline_mode": "maintenance_window", "grace_hours": 0, "away_hours": 48}).status_code == 200
    agent = get(f"/nodes/{node_uuid}")["agent"]
    assert (agent["deadline_mode"], agent["grace_hours"], agent["away_hours"]) == ("maintenance_window", 0, 48)
    # another node's window (a target must exist: an unknown UUID is 400)
    other = f"dn-other-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30, json={"hostname": other, "nodeId": other,
                                                                                                 "system": {"os": {"name": "Microsoft Windows 11 Pro"}}})
    assert r.status_code == 200, r.text
    other_uuid = requests.get(f"{API_URL}/api/v1/nodes/{other}", headers=HEADERS, timeout=10).json()["id"]
    created = []
    try:
        for name, target_type, target_id, start, end in (
                ("node", "node", node_uuid, "22:00", "04:00"), ("group", "group", group["id"], "03:00", "05:00"),
                ("other", "node", other_uuid, "01:00", "02:00")):
            r = requests.post(f"{API_URL}/api/v1/maintenance-windows", headers=HEADERS, timeout=10,
                              json={"name": f"dn-{name}-{uuid.uuid4().hex[:6]}", "startTime": start, "endTime": end,
                                    "daysOfWeek": [1, 2, 3], "timezone": "Europe/Berlin", "targetType": target_type, "targetId": target_id})
            assert r.status_code == 200, r.text
            created.append(r.json()["id"])
        agent = get(f"/nodes/{node_uuid}")["agent"]
        mine = sorted((w["start"], w["end"]) for w in agent["maintenance_windows"])
        assert ("22:00", "04:00") in mine and ("03:00", "05:00") in mine and ("01:00", "02:00") not in mine, mine
        assert all(w["days"] == [1, 2, 3] and w["timezone"] == "Europe/Berlin" for w in agent["maintenance_windows"]
                   if (w["start"], w["end"]) in (("22:00", "04:00"), ("03:00", "05:00")))
        # the job carries them too
        r = requests.post(f"{API_URL}/api/v1/nodes/reboot", headers=HEADERS, timeout=30,
                          json={"node_ids": [node_uuid], "when": "in", "minutes": 60})
        _, payload = pending_payload(host, r.json()["jobs"][0]["job_id"])
        assert payload["notifications"]["deadline_mode"] == "maintenance_window"
        assert ("22:00", "04:00") in [(w["start"], w["end"]) for w in payload["notifications"]["maintenance_windows"]]
    finally:
        for window_id in created:
            requests.delete(f"{API_URL}/api/v1/maintenance-windows/{window_id}", headers=HEADERS, timeout=10)


@pytest.fixture
def linux_node():
    """A Linux node as the Linux agent registers it: its node id is the hostname"""
    assert API_KEY, "INVENTORY_API_KEY must be set"
    host = f"dn-lnx-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": host, "nodeId": host, "system": {"os": {"name": "Ubuntu 24.04.1 LTS"}},
                            "updates": {"packageManager": "apt", "totalUpdates": 1, "securityUpdates": 0,
                                        "release": {"id": f"dn{uuid.uuid4().hex[:8]}", "versionId": "1"}, "updates": [
                                {"name": "openssl", "newVersion": "3.0.13-0ubuntu3.5", "arch": "amd64",
                                 "installedVersion": "3.0.13-0ubuntu3.4", "repository": "dn-updates", "security": False}]}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{host}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return host, r.json()["id"]


def linux_report(state, job_id, planned, restart_at, deadline, **extra):
    """The body the Linux agent sends (rn_report in agent.sh): every field, null where unset, ISO times in UTC with Z"""
    z = lambda t: t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None  # noqa: E731
    body = {"state": state, "reason": None, "left_to_user": False, "job_id": job_id, "planned_at": z(planned),
            "restart_at": z(restart_at), "deadline": z(deadline), "deadline_reason": "deadline", "postpones_used": 0,
            "postpones_max": 3, "postponed_by": None, "postponed_at": None, "error": None, "error_code": None, "failed_at": None}
    body.update({k: z(v) if isinstance(v, datetime) else v for k, v in extra.items()})
    return body


def test_linux_agent_restart_plan_shows_on_the_node(linux_node):
    """The Linux agent (0.6.0) plans the restart itself like the Windows agent: the reboot job carries the policy,
    its reports under the hostname show on the node page - planned, postponed, left to the user, refused by the
    system (exit code), cancelled - and it asks about a plan it kept over a service restart."""
    host, node_uuid = linux_node
    r = requests.post(f"{API_URL}/api/v1/nodes/reboot", headers=HEADERS, timeout=30,
                      json={"node_ids": [node_uuid], "when": "in", "minutes": 60, "message": "Kernel update"})
    assert r.status_code == 200, r.text
    job_id = r.json()["jobs"][0]["job_id"]
    job, payload = pending_payload(host, job_id)
    assert payload["action"] == "reboot" and payload["notifications"]["restart"]["show"] is True, payload
    assert payload.get("requested_by"), payload
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{job['instanceId']}/result", headers=AGENT, timeout=10,
                      json={"success": True, "status": "success", "exitCode": 0, "stdout": "Reboot planned for ..."})
    assert r.status_code == 200, r.text

    now = datetime.now(timezone.utc).replace(microsecond=0)
    planned, deadline = now + timedelta(hours=1), now + timedelta(hours=25)

    def post(body):
        r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json=body, timeout=10)
        assert r.status_code == 200, (body, r.text)

    def state():
        return requests.get(f"{API_URL}/api/v1/nodes/{node_uuid}/reboot", headers=HEADERS, timeout=10).json()["reboot"]

    post(linux_report("planned", job_id, planned, planned, deadline, deadline_reason="maintenance_window"))
    s = state()
    assert s["state"] == "restarting" and s["job_id"] == job_id, s
    assert datetime.fromisoformat(s["restart_at"]) == planned and datetime.fromisoformat(s["deadline"]) == deadline
    assert s["deadline_reason"] == "maintenance_window"

    # postponed by the session's user (the Linux user name, no domain)
    later = planned + timedelta(hours=1)
    post(linux_report("postponed", job_id, planned, later, deadline, postpones_used=1, postponed_by="anna", postponed_at=now))
    s = state()
    assert datetime.fromisoformat(s["restart_at"]) == later
    assert (s["postpone"]["by"], s["postpone"]["used"], s["postpone"]["max"]) == ("anna", 1, 3), s

    # "Restart later myself": the restart at the deadline at the latest
    post(linux_report("postponed", job_id, planned, deadline, deadline, postpones_used=1, postponed_by="anna",
                      postponed_at=now, left_to_user=True))
    s = state()
    assert s["postpone"]["left_to_user"] is True and datetime.fromisoformat(s["restart_at"]) == deadline, s

    # a restart the system refused: systemctl's exit code and message
    post(linux_report("failed", job_id, planned, deadline, deadline, error="Failed to reboot system: Access denied",
                      error_code=1, failed_at=now))
    s = state()
    assert s["failed"]["code"] == 1 and "Access denied" in s["failed"]["error"], s

    # the agent restarted (service restart, update): it asks before it resumes the kept plan
    r = requests.get(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, params={"job_id": job_id}, timeout=10)
    assert r.status_code == 200 and r.json()["status"] == "current", r.text

    # a cancel job: the agent withdraws the plan and reports it
    r = requests.post(f"{API_URL}/api/v1/nodes/reboot", headers=HEADERS, timeout=30,
                      json={"node_ids": [node_uuid], "action": "cancel"})
    assert r.status_code == 200 and len(r.json()["jobs"]) == 1, r.text
    r = requests.get(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, params={"job_id": job_id}, timeout=10)
    assert r.json()["status"] == "cancelled", r.text
    post(linux_report("cancelled", job_id, planned, deadline, deadline, reason="cancelled on the server"))
    assert state() is None


def test_linux_patch_install_with_reboot_carries_the_policy(linux_node):
    """A Linux installation that may restart (reboot_policy force / schedule) carries the policy; no_reboot does not"""
    host, node_uuid = linux_node
    for policy, carried in (("force", True), ("no_reboot", False)):
        r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
            "name": f"install {policy}", "targetType": "device", "targetId": node_uuid, "commandType": "patch_install",
            "commandData": {"packages": ["openssl"], "approveForNode": True, "reboot_policy": policy}})
        assert r.status_code == 200, r.text
        _, payload = pending_payload(host, r.json()["id"])
        assert ("notifications" in payload) is carried, (policy, payload)


def test_linux_node_has_no_active_hours(fleet_restored, linux_node, node):
    """Linux has no active hours: a Linux node that inherits "outside active hours" restarts at the deadline - its
    effective value says so (with where the setting came from), the agent and the reboot job get `deadline`. A node
    value of that kind stays stored as it is. A Windows node keeps the mode."""
    host, node_uuid = linux_node
    assert put("", {**get("")["settings"], "deadline_mode": "active_hours"}).status_code == 200
    answer = get(f"/nodes/{node_uuid}")
    assert answer["os"] == "linux"
    assert answer["effective"]["values"]["deadline_mode"] == "deadline"
    assert answer["effective"]["origins"]["deadline_mode"] == {"source": "fleet", "group": None, "configured": "active_hours",
                                                               "note": "linux_no_active_hours"}
    assert answer["agent"]["deadline_mode"] == "deadline"
    r = requests.post(f"{API_URL}/api/v1/nodes/reboot", headers=HEADERS, timeout=30,
                      json={"node_ids": [node_uuid], "when": "in", "minutes": 60})
    assert r.status_code == 200, r.text
    _, payload = pending_payload(host, r.json()["jobs"][0]["job_id"])
    assert payload["notifications"]["deadline_mode"] == "deadline"
    # the node's own value: stored unchanged, in effect at the deadline
    assert put(f"/nodes/{node_uuid}", {"deadline_mode": "active_hours"}).status_code == 200
    answer = get(f"/nodes/{node_uuid}")
    assert answer["settings"] == {"deadline_mode": "active_hours"}
    assert (answer["effective"]["values"]["deadline_mode"], answer["effective"]["origins"]["deadline_mode"]["source"],
            answer["effective"]["origins"]["deadline_mode"]["note"]) == ("deadline", "node", "linux_no_active_hours")
    # a Windows node keeps the mode
    answer = get(f"/nodes/{node[1]}")
    assert (answer["os"], answer["effective"]["values"]["deadline_mode"], answer["agent"]["deadline_mode"]) == \
        ("windows", "active_hours", "active_hours")
    assert "note" not in answer["effective"]["origins"]["deadline_mode"]
def test_restart_notice_delivery_shows_on_the_node(node):
    """The agent reports whether the restart notice reached a signed-on user (`state: notice`, only on a change): stored
    with the plan's row and shown with the restart on the node page; a new plan clears it; an older agent sends none -
    no notice field at all."""
    host, node_uuid = node
    r = requests.post(f"{API_URL}/api/v1/nodes/reboot", headers=HEADERS, timeout=30,
                      json={"node_ids": [node_uuid], "when": "in", "minutes": 60})
    assert r.status_code == 200, r.text
    job_id = r.json()["jobs"][0]["job_id"]
    now = datetime.now(timezone.utc)
    at = now + timedelta(hours=1)
    planned = {"state": "planned", "job_id": job_id, "planned_at": at.isoformat(), "restart_at": at.isoformat(),
               "deadline": (at + timedelta(hours=72)).isoformat(), "postpones_used": 0, "postpones_max": 3}
    assert requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json=planned, timeout=10).status_code == 200

    def reboot():
        return requests.get(f"{API_URL}/api/v1/nodes/{node_uuid}/reboot", headers=HEADERS, timeout=10).json()["reboot"]

    # an older agent: the plan only - no notice line, not "unknown"
    assert "notice" not in reboot(), reboot()

    r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, timeout=10,
                      json={"state": "notice", "job_id": job_id, "notice": "nobody_signed_on", "notice_at": now.isoformat()})
    assert r.status_code == 200 and r.json()["stored"] is True, r.text
    state = reboot()
    assert state["notice"]["state"] == "nobody_signed_on" and state["state"] == "restarting", state

    shown_at = now + timedelta(minutes=2)
    r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, timeout=10,
                      json={"state": "notice", "job_id": job_id, "notice": "shown", "notice_at": shown_at.isoformat()})
    assert r.status_code == 200, r.text
    state = reboot()
    assert state["notice"]["state"] == "shown" and datetime.fromisoformat(state["notice"]["at"]) == shown_at, state

    # a postpone keeps it; a new plan clears it (its notice has not gone out yet)
    postponed = {**planned, "state": "postponed", "postpones_used": 1, "postponed_by": "CONTOSO\\anna", "postponed_at": now.isoformat()}
    assert requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json=postponed, timeout=10).status_code == 200
    assert reboot()["notice"]["state"] == "shown"
    assert requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json=planned, timeout=10).status_code == 200
    assert "notice" not in reboot()

    # another plan's notice is not stored; bad values are refused
    r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, timeout=10,
                      json={"state": "notice", "job_id": str(uuid.uuid4()), "notice": "shown"})
    assert r.status_code == 200 and r.json()["stored"] is False, r.text
    for bad in ({"state": "notice", "job_id": job_id, "notice": "unknown"}, {"state": "notice", "job_id": "x", "notice": "shown"},
                {"state": "notice", "job_id": job_id, "notice": "shown", "notice_at": "soon"}):
        r = requests.post(f"{API_URL}/api/v1/agent/restart/{host}", headers=AGENT, json=bad, timeout=10)
        assert r.status_code == 400, (bad, r.text)
