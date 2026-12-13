"""An admin starts a cluster node's waiting install outside a maintenance window (cluster_window.force): the install is
handed out at the next poll without a window, still without a restart, audited with the reason, and shown with who
started it; only admins may (403 for others), it still waits while another node of its cluster installs, a node that is
no cluster node has nothing to force (400), and forcing again changes nothing."""
import json
import uuid

import requests
from test_cluster_maintenance_window import (  # noqa: F401 - the windows and library_version fixtures
    AGENT,
    API_URL,
    HEADERS,
    REASON,
    approved_kb,
    cluster,
    create_job,
    deployment,
    deployment_node,
    finish,
    handed_out,
    job,
    library_version,
    node,
    node_deployments,
    node_state,
    windows,
)

API = f"{API_URL}/api/v1"
ADMIN = {"Authorization": HEADERS["Authorization"]}
EMERGENCY = "Critical out-of-band patch, cannot wait for Saturday"


def force(node_uuid, headers=None, **body):
    return requests.post(f"{API}/nodes/{node_uuid}/install-window/force", headers=headers or ADMIN, timeout=10,
                         json={"reason": EMERGENCY, **body})


def admin_name():
    r = requests.get(f"{API}/auth/me", headers=ADMIN, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["username"]


def operator():
    name = f"cforce-{uuid.uuid4().hex[:8]}"
    password = f"Op-{uuid.uuid4().hex[:10]}9!"
    r = requests.post(f"{API}/users", headers=ADMIN, json={"username": name, "password": password}, timeout=10)
    assert r.status_code in (200, 201), r.text
    user_id = r.json()["id"]
    assert requests.post(f"{API}/users/{user_id}/roles/operator", headers=ADMIN, timeout=10).status_code == 200
    login = requests.post(f"{API}/auth/login", json={"username": name, "password": password}, timeout=10)
    assert login.status_code == 200, login.text
    return user_id, {"Authorization": f"Bearer {login.json()['access_token']}"}


def audit(resource_id):
    r = requests.get(f"{API}/audit", headers=HEADERS, timeout=10,
                     params={"action": "install.cluster_window_force", "resource_id": resource_id})
    assert r.status_code == 200, r.text
    body = r.json()
    entries = next(v for v in body.values() if isinstance(v, list)) if isinstance(body, dict) else body
    return [{**e, "details": json.loads(e["details"]) if isinstance(e["details"], str) else e["details"]}
            for e in entries]


def test_admin_starts_a_waiting_install_without_a_restart():
    hostname, node_uuid = node(cluster())
    # the job asks for a restart: a cluster node still gets none (cluster_guard)
    job_id = create_job(node_uuid, "patch_install", {"kb_ids": [approved_kb(hostname)], "reboot_policy": "force"})
    assert handed_out(hostname, job_id) == []
    instance = job(job_id)["instances"][0]
    assert instance["waiting_detail"]["wait"] == "no_window"

    r = force(node_uuid, kind="job_instance", id=instance["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert [i["id"] for i in body["forced"]] == [str(instance["id"])] and body["unchanged"] == []
    assert body["cluster"]["nodes"] == 2 and body["cluster"]["s2d"] is True and body["busy_node"] is None

    run = job(job_id)["instances"][0]
    assert run["forced_by"] == admin_name() and run["forced_reason"] == EMERGENCY and run["forced_at"]
    # it no longer waits for a window
    assert run["waiting_reason"] is None and run["waiting_detail"] is None
    # handed out at the next poll, no window needed, and without a restart
    [got] = handed_out(hostname, job_id)
    payload = json.loads(got["commandPayload"])
    assert payload["reboot_policy"] == "no_reboot" and payload["reboot_blocked"] == "cluster_node"
    run = job(job_id)["instances"][0]
    assert run["status"] == "queued" and run["waiting_reason"] is None and run["forced_by"] == admin_name()

    [entry] = audit(job_id)
    assert entry["details"]["reason"] == EMERGENCY and entry["details"]["node_id"] == node_uuid
    assert entry["details"]["hostname"] == hostname and entry["details"]["cluster"] == body["cluster"]["name"]
    assert entry["details"]["item_id"] == str(instance["id"]) and entry["details"]["by"] == admin_name()

    # forcing again (it runs now) changes nothing and is not audited again
    r = force(node_uuid, kind="job_instance", id=instance["id"])
    assert r.status_code == 200, r.text
    assert r.json()["forced"] == [] and r.json()["unchanged"][0]["status"] == "queued"
    assert len(audit(job_id)) == 1


def test_only_admins():
    hostname, node_uuid = node(cluster())
    job_id = create_job(node_uuid, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
    assert handed_out(hostname, job_id) == []
    user_id, headers = operator()
    try:
        assert force(node_uuid, headers=headers).status_code == 403
        assert force(node_uuid, headers=AGENT).status_code == 403
    finally:
        requests.delete(f"{API}/users/{user_id}", headers=ADMIN, timeout=10)
    run = job(job_id)["instances"][0]
    assert run["forced_by"] is None and run["waiting_reason"] == REASON
    assert handed_out(hostname, job_id) == []


def test_a_forced_install_still_waits_for_the_other_node(windows):
    shared = cluster()
    host_a, node_a = node(shared)
    host_b, node_b = node(shared)
    windows(node_a)  # only A has a window
    job_a = create_job(node_a, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
    [a] = handed_out(host_a, job_a)
    job_b = create_job(node_b, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
    assert handed_out(host_b, job_b) == []
    r = force(node_b)
    assert r.status_code == 200 and r.json()["busy_node"] == host_a, r.text
    # A installs: the forced install of B waits for it, and says so
    assert handed_out(host_b, job_b) == []
    run = job(job_b)["instances"][0]
    assert run["waiting_detail"]["wait"] == "cluster_busy" and run["waiting_detail"]["busy_node"] == host_a
    assert run["waiting_detail"]["forced"] is True and run["forced_by"]
    finish(a["instanceId"])
    # A is done: B gets it, without a window of its own
    assert len(handed_out(host_b, job_b)) == 1


def test_all_waiting_installs_of_a_node(library_version):
    hostname, node_uuid = node(cluster())
    job_id = create_job(node_uuid, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
    dep_id = deployment(library_version, node_uuid)
    assert handed_out(hostname, job_id) == []
    assert [d for d in node_deployments(hostname) if str(d["deployment_id"]) == dep_id] == []
    assert node_state(node_uuid)["install_window"]["waiting"] == 2

    r = force(node_uuid)
    assert r.status_code == 200, r.text
    assert sorted(i["kind"] for i in r.json()["forced"]) == ["deployment", "job_instance"]
    assert deployment_node(dep_id, node_uuid)["forced_reason"] == EMERGENCY
    got = [d for d in node_deployments(hostname) if str(d["deployment_id"]) == dep_id]
    assert len(got) == 1 and "forced" not in got[0]
    assert len(handed_out(hostname, job_id)) == 1
    assert len(audit(dep_id)) == 1 and len(audit(job_id)) == 1


def test_nothing_to_force():
    # a node that is no cluster node: its installs never wait
    _, plain = node(None, prefix="cforce-plain")
    r = force(plain)
    assert r.status_code == 400 and "cluster" in r.text.lower()
    _, node_uuid = node(cluster())
    assert force(node_uuid, reason="  ").status_code == 400
    assert force(node_uuid, kind="job_instance", id=str(uuid.uuid4())).status_code == 404
    assert force(node_uuid, kind="nonsense", id="1").status_code == 400
    assert requests.post(f"{API}/nodes/{uuid.uuid4()}/install-window/force", headers=ADMIN, timeout=10,
                         json={"reason": EMERGENCY}).status_code == 404


def test_reason_is_kept_short():
    _, node_uuid = node(cluster())
    assert force(node_uuid, reason="x" * 501).status_code == 400
