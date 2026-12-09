"""The agent releases this server serves and the release mirror (Admin -> Agents), and the "outdated" fields.

The CI stack runs with AGENT_RELEASE_MIRROR=off and without an agent-releases folder: the status says the
mirror is off and names the Linux agent only; "Check now" needs settings:write and starts nothing. A Linux
node whose agent is older than the server's agent.sh is outdated in the node, Nodes list and agents answers.
"""
import os
import time
import uuid

import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}
AGENT = {"X-API-Key": os.getenv("INVENTORY_API_KEY") or ""}


def _viewer():
    name, password = f"mirror-viewer-{uuid.uuid4().hex[:8]}", f"Mirror-{uuid.uuid4().hex[:10]}9!"
    r = requests.post(f"{API}/users", headers=ADMIN, json={"username": name, "password": password}, timeout=10)
    assert r.status_code in (200, 201), r.text
    user_id = r.json()["id"]
    assert requests.post(f"{API}/users/{user_id}/roles/viewer", headers=ADMIN, timeout=10).status_code == 200
    token = requests.post(f"{API}/auth/login", json={"username": name, "password": password}, timeout=10).json()["access_token"]
    return user_id, {"Authorization": f"Bearer {token}"}


def _linux_version():
    r = requests.get(f"{API}/agent/releases/linux/latest", timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["version"]


def test_release_status_with_the_mirror_off():
    r = requests.get(f"{API}/admin/agent-releases", headers=ADMIN, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enabled"] is False
    assert body["served"]["linux"]["version"] == _linux_version() and body["served"]["linux"]["since"]
    assert set(body["served"]) == {"zip", "msi", "linux"}
    assert body["mirror"]["running"] is False and body["mirror"]["held"] == []
    assert body["publisher"].startswith("CN=")
    assert set(body["github"]) == {"version", "published_at", "newer_than_served"}


def test_check_now_needs_settings_write():
    user_id, viewer = _viewer()
    try:
        assert requests.get(f"{API}/admin/agent-releases", headers=viewer, timeout=10).status_code == 200
        assert requests.post(f"{API}/admin/agent-releases/check", headers=viewer, timeout=10).status_code == 403
    finally:
        requests.delete(f"{API}/users/{user_id}", headers=ADMIN, timeout=10)
    assert requests.post(f"{API}/admin/agent-releases/check", headers=AGENT, timeout=10).status_code in (401, 403)
    assert requests.get(f"{API}/admin/agent-releases", timeout=10).status_code in (401, 403)
    r = requests.post(f"{API}/admin/agent-releases/check", headers=ADMIN, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["started"] is False and r.json()["reason"] == "off"
    assert r.json()["status"]["enabled"] is False


def _push(host, os_name, version, installation=None):
    system = {"os": {"name": os_name, "agentVersion": version}}
    if installation:
        system["agentInstallation"] = installation
    r = requests.post(f"{API}/inventory/full", headers={**AGENT, **ADMIN}, timeout=30,
                      json={"hostname": host, "nodeId": host, "system": system})
    assert r.status_code == 200, r.text
    return requests.get(f"{API}/nodes/{host}", headers=ADMIN, timeout=10).json()


def test_outdated_fields_in_node_list_and_agents():
    latest = _linux_version()
    old = _push(f"mirror-lx-old-{uuid.uuid4().hex[:6]}", "Debian GNU/Linux 13 (trixie)", "0.0.1-linux")
    current = _push(f"mirror-lx-cur-{uuid.uuid4().hex[:6]}", "Debian GNU/Linux 13 (trixie)", latest)
    # a Windows node: this server serves no ZIP or MSI, so it is not outdated
    windows = _push(f"mirror-win-{uuid.uuid4().hex[:6]}", "Microsoft Windows 11 Pro", "0.9.6",
                    {"method": "msi", "deployedBy": [], "evidence": [], "errors": []})

    update = old["agent_update"]
    assert (update["outdated"], update["latest"], update["package"], update["reason"]) == (True, latest, "linux", None)
    assert update["since"]  # when the server began serving it: the agent checks every 6 hours
    assert current["agent_update"]["outdated"] is False
    assert windows["agent_update"]["package"] == "msi" and windows["agent_update"]["outdated"] is False

    nodes = {n["id"]: n for n in requests.get(f"{API}/nodes", headers=ADMIN, timeout=30).json()["nodes"]}
    assert (nodes[old["id"]]["agent_outdated"], nodes[old["id"]]["agent_latest"]) == (True, latest)
    assert (nodes[current["id"]]["agent_outdated"], nodes[current["id"]]["agent_latest"]) == (False, None)
    assert nodes[windows["id"]]["agent_outdated"] is False

    # Admin -> Agents: the node directory picks up new nodes at its next refresh (at most a minute)
    deadline = time.time() + 100
    while True:
        body = requests.get(f"{API}/admin/agent-status?status=outdated&limit=200", headers=ADMIN, timeout=10).json()
        ids = {a["id"] for a in body["agents"]}
        if old["id"] in ids or time.time() > deadline:
            break
        time.sleep(2)
    assert old["id"] in ids and current["id"] not in ids and windows["id"] not in ids
    row = next(a for a in body["agents"] if a["id"] == old["id"])
    assert (row["agent_outdated"], row["agent_latest"]) == (True, latest)
    assert body["summary"]["outdated"] >= 1 and body["summary"]["registered"] >= 3
    assert all(a["agent_outdated"] for a in body["agents"])
