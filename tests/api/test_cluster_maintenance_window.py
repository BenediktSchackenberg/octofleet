"""Installs on a failover cluster node only in a maintenance window, one node of a cluster at a time (cluster_window):
each install path outside a window waits with the reason and no agent job, inside a window it is handed out, two nodes
of one cluster in one window get it one after the other, other nodes are unchanged, an unknown cluster state counts as
a cluster node, the audit log says when an install was turned into a waiting one."""
import datetime
import json
import os
import random
import uuid

import pytest
import requests

from test_cluster_run_confirm import windows_update

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
TOKEN = os.getenv("TEST_ADMIN_TOKEN", "")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
AGENT = {"X-API-Key": API_KEY or "", "Content-Type": "application/json"}
WINDOWS = {"name": "Microsoft Windows Server 2025 Datacenter"}
REASON = "cluster_maintenance_window"


SDDC_GROUP = {"name": "SDDC Group", "type": 123, "typeName": "Core SDDC", "isCore": True, "state": 0, "stateName": "Online",
              "ownerNode": "NODE-A", "resources": [
                  {"name": "Cluster Virtual Disk (ClusterPerformanceHistory)", "type": "Physical Disk", "state": 2, "stateName": "Online"},
                  {"name": "Health", "type": "Health Service", "state": 2, "stateName": "Online"},
                  {"name": "SDDC Management", "type": "SDDC Management", "state": 2, "stateName": "Online"}]}


def healthy_inventory(name, s2d=True, nodes=("NODE-A", "NODE-B")):
    """C8-14: the cluster's inventory as its agents send it - every node Up and, with S2D, storage healthy (the gate holds
    every install of a cluster whose state is not known or not healthy)"""
    at = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    parts = {"nodes": {"ok": True, "items": [{"name": n, "state": 0, "stateName": "Up", "drain": 0} for n in nodes]}}
    if s2d:
        parts.update({
            "virtualDisks": {"ok": True, "items": [{"name": "Volume1", "health": 0, "healthName": "Healthy",
                                                    "operationalStatus": ["OK"], "statusCodes": [2]}]},
            "disks": {"ok": True, "items": [{"name": n, "total": 4, "healthy": 4, "warning": 0, "unhealthy": 0, "unknownHealth": 0,
                                             "maintenance": 0, "disks": []} for n in nodes]},
            "jobs": {"ok": True, "items": []},
            # C8-8: the S2D Health Service's group as the lab read it (GroupType 123, its resources Online)
            "roles": {"ok": True, "items": [SDDC_GROUP]},
            # Q1 (round 10): the Health Service's faults read, none
            "faults": {"ok": True, "items": []}})
    return {"id": str(cluster_uuid(name)), "name": name, "s2d": s2d, "readAt": at, "parts": parts}


def cluster_uuid(name):
    """The test cluster's reported unique Id (one per name: every node of a shared cluster reports the same)"""
    return uuid.uuid5(uuid.NAMESPACE_URL, "octofleet-test-cluster:" + name.lower())


def allow_outside_runs(name):
    """C8-11: an S2D cluster's installs go only through cluster runs by default - these tests are about the windows, so
    their cluster lets installs go outside runs (as an admin would, with a reason)"""
    r = requests.put(f"{API_URL}/api/v1/clusters/{cluster_uuid(name)}/runs-only", headers=HEADERS, timeout=10,
                     json={"on": False, "reason": "API test: about the maintenance windows"})
    assert r.status_code == 200 and r.json()["on"] is False, r.text


def cluster(name=None):
    """A cluster of its own per test (one node at a time is per cluster), healthy (C8-14)"""
    name = name or f"CLU-{uuid.uuid4().hex[:6].upper()}"
    return {"member": True, "state": "member", "name": name, "nodes": ["NODE-A", "NODE-B"], "s2d": True, "error": None,
            "inventory": healthy_inventory(name)}


def node(system_cluster=None, prefix="cmw", os_name=WINDOWS, allow=True):
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = f"{prefix}-{uuid.uuid4().hex[:8]}"
    system = {"os": os_name, **({"cluster": system_cluster} if system_cluster else {})}
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "system": system})
    assert r.status_code == 200, r.text
    if allow and isinstance(system_cluster, dict) and (system_cluster.get("inventory") or {}).get("s2d"):
        allow_outside_runs(system_cluster["name"])
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return hostname, r.json()["id"]


@pytest.fixture
def windows():
    """Create maintenance windows for a node; deleted afterwards. open=True: every day, all day (UTC); open=False:
    only tomorrow (UTC)"""
    created = []

    def make(node_uuid, open_now=True):
        tomorrow = datetime.datetime.now(datetime.timezone.utc).isoweekday() % 7 + 1
        r = requests.post(f"{API_URL}/api/v1/maintenance-windows", headers=HEADERS, timeout=10, json={
            "name": f"cmw-{'open' if open_now else 'closed'}-{uuid.uuid4().hex[:6]}", "startTime": "00:00",
            "endTime": "23:59:59", "daysOfWeek": [1, 2, 3, 4, 5, 6, 7] if open_now else [tomorrow],
            "timezone": "UTC", "targetType": "node", "targetId": node_uuid})
        assert r.status_code == 200, r.text
        created.append(r.json()["id"])
        return r.json()["id"]
    yield make
    for w in created:
        requests.delete(f"{API_URL}/api/v1/maintenance-windows/{w}", headers=HEADERS, timeout=10)


def pending(hostname):
    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{hostname}", headers=AGENT, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["jobs"]


def create_job(node_uuid, command_type, data):
    r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": f"cluster window {command_type}", "targetType": "device", "targetId": node_uuid,
        "commandType": command_type, "commandData": data})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def job(job_id):
    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def handed_out(hostname, job_id):
    return [j for j in pending(hostname) if str(j["jobId"]) == job_id]


def finish(instance_id, success=True):
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{instance_id}/result", headers=AGENT, timeout=10,
                      json={"success": success, "exitCode": 0 if success else 1, "stdout": "done"})
    assert r.status_code == 200, r.text


def approved_kb(hostname):
    kb = f"KB57{random.randint(10000, 99999)}"
    r = requests.post(f"{API_URL}/api/v1/patches/scan-results", headers=AGENT, timeout=10, json={
        "node_id": hostname, "scan": {"status": "succeeded", "source": "wsus"},
        "patches": [{"kb_id": kb, "title": f"2026-12 Cumulative Update ({kb})", "category": "security",
                     "severity": "Critical", "update_id": str(uuid.uuid4())}]})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/patches/catalog", headers=HEADERS, params={"search": kb}, timeout=10)
    entry = next(p for p in r.json()["items"] if p["kb_id"] == kb)
    assert requests.patch(f"{API_URL}/api/v1/patches/catalog/{entry['id']}/approve", headers=HEADERS,
                          timeout=10).status_code == 200
    return kb


def node_state(node_uuid):
    r = requests.get(f"{API_URL}/api/v1/nodes/{node_uuid}/reboot", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture(scope="module")
def library_version():
    """A software library package with one version (a Windows installer with a download URL)"""
    r = requests.post(f"{API_URL}/api/v1/packages", headers=HEADERS, timeout=10,
                      json={"name": f"cmw-{uuid.uuid4().hex[:8]}", "displayName": "Cluster window test"})
    assert r.status_code == 200, r.text
    package_id = r.json()["id"]
    r = requests.post(f"{API_URL}/api/v1/packages/{package_id}/versions", headers=HEADERS, timeout=10,
                      json={"version": "1.0", "filename": "setup.msi", "downloadUrl": "https://example.test/setup.msi"})
    assert r.status_code == 200, r.text
    yield package_id, r.json()["id"]
    requests.delete(f"{API_URL}/api/v1/packages/{package_id}", headers=HEADERS, timeout=10)


LINUX = {"name": "Rocky Linux 9.6 (Blue Onyx)"}
REPOSITORY = {"source": "repository", "packageNames": ["tree"]}
# uninstall and update work with repository packages, which only a Linux agent runs: the rule is the same for any node
# the server counts as a cluster node
INSTALL_JOBS = [
    ("patch_install", WINDOWS, lambda host, lib: {"kb_ids": [approved_kb(host)], "reboot_policy": "no_reboot"}),
    ("install_package", WINDOWS, lambda host, lib: {"packageId": lib[0], "versionId": lib[1]}),
    ("uninstall_package", LINUX, lambda host, lib: REPOSITORY),
    ("update_package", LINUX, lambda host, lib: REPOSITORY),
]


@pytest.mark.parametrize("command_type,os_name,data", INSTALL_JOBS, ids=[t for t, _, _ in INSTALL_JOBS])
def test_install_job_outside_a_window_waits(command_type, os_name, data, library_version, windows):
    hostname, node_uuid = node(cluster(), os_name=os_name)
    job_id = create_job(node_uuid, command_type, data(hostname, library_version))
    assert handed_out(hostname, job_id) == []
    got = job(job_id)
    [run] = got["instances"]
    assert run["status"] == "pending" and run["waiting_reason"] == REASON
    assert run["waiting_detail"]["wait"] == "no_window" and run["waiting_detail"]["cluster"].startswith("CLU-")
    assert got["instance_counts"]["waiting"] == 1
    # the node's job list and the fleet's say it too
    r = requests.get(f"{API_URL}/api/v1/jobs", headers=HEADERS, params={"node": node_uuid}, timeout=10)
    row = next(j for j in r.json()["jobs"] if str(j["job_id"]) == job_id)
    assert row["waiting"] == 1 and row["waiting_reason"] == REASON
    assert row["node_result"]["waiting_reason"] == REASON and row["node_result"]["waiting_detail"]["wait"] == "no_window"
    # a window that applies but is not open now
    windows(node_uuid, open_now=False)
    assert handed_out(hostname, job_id) == []
    assert job(job_id)["instances"][0]["waiting_detail"]["wait"] == "window_closed"
    # inside a window: handed out, the reason is gone
    windows(node_uuid, open_now=True)
    assert len(handed_out(hostname, job_id)) == 1
    run = job(job_id)["instances"][0]
    assert run["status"] == "queued" and run["waiting_reason"] is None and run["waiting_detail"] is None


def test_waiting_is_audited_once():
    hostname, node_uuid = node(cluster())
    job_id = create_job(node_uuid, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
    instance_id = job(job_id)["instances"][0]["id"]
    for _ in range(2):
        assert handed_out(hostname, job_id) == []
    r = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, timeout=10,
                     params={"action": "install.cluster_window_wait", "resource_id": instance_id})
    assert r.status_code == 200, r.text
    body = r.json()
    entries = next(v for v in body.values() if isinstance(v, list)) if isinstance(body, dict) else body
    assert len(entries) == 1, entries
    details = entries[0]["details"]
    details = json.loads(details) if isinstance(details, str) else details
    assert details["node_id"] == node_uuid and details["wait"] == "no_window" and details["command_type"] == "install_package"


def test_ordinary_node_is_unchanged():
    hostname, node_uuid = node(None, prefix="cmw-plain")
    job_id = create_job(node_uuid, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
    assert len(handed_out(hostname, job_id)) == 1
    assert job(job_id)["instances"][0]["waiting_reason"] is None
    assert node_state(node_uuid)["install_window"] is None


def test_unknown_cluster_state_counts_as_a_cluster_node(windows):
    hostname, node_uuid = node({"member": True, "state": "unknown", "nodes": [], "error": "Access denied"})
    job_id = create_job(node_uuid, "patch_install", {"kb_ids": [approved_kb(hostname)], "reboot_policy": "no_reboot"})
    assert handed_out(hostname, job_id) == []
    detail = job(job_id)["instances"][0]["waiting_detail"]
    # C8-14: the cluster's state is not known (no inventory: membership not readable) - never healthy: held even in a window
    assert detail["wait"] == "cluster_not_healthy" and detail["cluster_state"] == "unknown" and detail["cluster"] is None
    assert detail["problems"] == [{"c": "unknown", "part": "inventory"}]
    windows(node_uuid)
    assert handed_out(hostname, job_id) == []
    assert job(job_id)["instances"][0]["waiting_detail"]["wait"] == "cluster_not_healthy"


def test_other_jobs_are_not_held():
    hostname, node_uuid = node(cluster())
    job_id = create_job(node_uuid, "script", {"script": "Get-Date"})
    assert len(handed_out(hostname, job_id)) == 1


def test_node_page_says_why(windows):
    hostname, node_uuid = node(cluster())
    create_job(node_uuid, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
    pending(hostname)
    state = node_state(node_uuid)["install_window"]
    assert state == {"windows": [], "open": False, "waiting": 1}
    window_id = windows(node_uuid, open_now=False)
    state = node_state(node_uuid)["install_window"]
    assert state["windows"][0]["id"] == window_id and state["windows"][0]["open"] is False and state["open"] is False


def test_two_nodes_of_one_cluster_one_at_a_time(windows):
    shared = cluster()
    host_a, node_a = node(shared)
    host_b, node_b = node(shared)
    windows(node_a)
    windows(node_b)
    job_a = create_job(node_a, "patch_install", {"kb_ids": [approved_kb(host_a)], "reboot_policy": "no_reboot"})
    job_b = create_job(node_b, "patch_install", {"kb_ids": [approved_kb(host_b)], "reboot_policy": "no_reboot"})
    [a] = handed_out(host_a, job_a)
    # A installs: B waits for it
    assert handed_out(host_b, job_b) == []
    detail = job(job_b)["instances"][0]["waiting_detail"]
    assert detail["wait"] == "cluster_busy" and detail["busy_node"] == host_a
    # a second install for A itself is fine (one node at a time, not one install)
    job_a2 = create_job(node_a, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
    [a2] = handed_out(host_a, job_a2)
    finish(a["instanceId"])
    assert handed_out(host_b, job_b) == []
    # A's last install finished (a failure counts as finished): B's turn, and now A waits for B
    finish(a2["instanceId"], success=False)
    assert len(handed_out(host_b, job_b)) == 1
    job_a3 = create_job(node_a, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
    assert handed_out(host_a, job_a3) == []
    assert job(job_a3)["instances"][0]["waiting_detail"]["busy_node"] == host_b
    # another cluster is not held by this one
    host_c, node_c = node(cluster())
    windows(node_c)
    job_c = create_job(node_c, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
    assert len(handed_out(host_c, job_c)) == 1


def test_fleet_install_waits_and_says_so(windows):
    hostname, node_uuid = node(cluster())
    approved_kb(hostname)
    r = requests.post(f"{API_URL}/api/v1/patches/fleet/install", headers=HEADERS, timeout=30,
                      json={"node_ids": [node_uuid], "reboot_policy": "no_reboot"})
    assert r.status_code == 200, r.text
    [created] = r.json()["jobs"]
    assert created["install_window"] == REASON
    assert handed_out(hostname, created["job_id"]) == []
    r = requests.get(f"{API_URL}/api/v1/patches/fleet", headers=HEADERS, params={"q": hostname, "limit": 10}, timeout=30)
    row = next(n for n in r.json()["nodes"] if n["id"] == node_uuid)
    assert row["installation"]["state"] == "installing"
    assert row["installation"]["waiting_reason"] == REASON and row["installation"]["waiting_detail"]["wait"] == "no_window"


def deployment(library_version, node_uuid, **extra):
    r = requests.post(f"{API_URL}/api/v1/deployments", headers=HEADERS, timeout=10, json={
        "name": f"cmw-{uuid.uuid4().hex[:6]}", "packageVersionId": library_version[1], "targetType": "node",
        "targetId": node_uuid, **extra})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def node_deployments(hostname):
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}/deployments", headers=AGENT, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def deployment_node(dep_id, node_uuid):
    r = requests.get(f"{API_URL}/api/v1/deployments/{dep_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return next(n for n in r.json()["nodes"] if str(n["node_id"]) == node_uuid)


@pytest.mark.parametrize("mode", ["required", "uninstall"])
def test_deployment_waits_whatever_its_flag_says(mode, library_version, windows):
    hostname, node_uuid = node(cluster())
    dep_id = deployment(library_version, node_uuid, mode=mode, maintenanceWindowOnly=False)
    assert [d for d in node_deployments(hostname) if str(d["deployment_id"]) == dep_id] == []
    row = deployment_node(dep_id, node_uuid)
    assert row["waiting_reason"] == REASON and row["waiting_detail"]["wait"] == "no_window"
    r = requests.get(f"{API_URL}/api/v1/deployments", headers=HEADERS, timeout=10)
    assert next(d for d in r.json() if str(d["id"]) == dep_id)["waiting_count"] == 1
    windows(node_uuid)
    got = [d for d in node_deployments(hostname) if str(d["deployment_id"]) == dep_id]
    assert len(got) == 1 and "status_id" not in got[0]
    assert deployment_node(dep_id, node_uuid)["waiting_reason"] is None


def test_deployment_and_job_share_one_cluster(library_version, windows):
    shared = cluster()
    host_a, node_a = node(shared)
    host_b, node_b = node(shared)
    windows(node_a)
    windows(node_b)
    dep_id = deployment(library_version, node_a)
    assert len([d for d in node_deployments(host_a) if str(d["deployment_id"]) == dep_id]) == 1
    # A's deployment was handed out and not reported: B waits
    job_b = create_job(node_b, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
    assert handed_out(host_b, job_b) == []
    assert job(job_b)["instances"][0]["waiting_detail"]["busy_node"] == host_a
    # A reports it finished: B's turn
    r = requests.post(f"{API_URL}/api/v1/nodes/{node_a}/deployments/{dep_id}/status", headers=AGENT, timeout=10,
                      json={"status": "success", "exitCode": 0})
    assert r.status_code == 200, r.text
    assert len(handed_out(host_b, job_b)) == 1


def test_window_only_deployment_on_an_ordinary_node(library_version, windows):
    """The deployment flag "Run only in maintenance windows" (d6566bf7) for a node that is no cluster node"""
    hostname, node_uuid = node(None, prefix="cmw-plain")
    dep_id = deployment(library_version, node_uuid, maintenanceWindowOnly=True)
    open_now = requests.get(f"{API_URL}/api/v1/maintenance-windows/check/{node_uuid}", headers=HEADERS,
                            timeout=10).json()["in_maintenance_window"]
    listed = [d for d in node_deployments(hostname) if str(d["deployment_id"]) == dep_id]
    assert len(listed) == (1 if open_now else 0)
    windows(node_uuid)
    assert len([d for d in node_deployments(hostname) if str(d["deployment_id"]) == dep_id]) == 1
    # an ordinary node never gets the waiting reason
    assert deployment_node(dep_id, node_uuid)["waiting_reason"] is None
    no_flag = deployment(library_version, node_uuid)
    assert len([d for d in node_deployments(hostname) if str(d["deployment_id"]) == no_flag]) == 1


def test_long_poll_does_not_wake_for_a_waiting_install():
    hostname, node_uuid = node(cluster())
    job_id = create_job(node_uuid, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
    assert handed_out(hostname, job_id) == []
    # the job's creation woke the agent once (a notify); after that poll, the waiting install does not wake it
    for _ in range(2):
        r = requests.get(f"{API_URL}/api/v1/agent/wait/{hostname}", headers=AGENT,
                         params={"kinds": "jobs", "timeout": 1}, timeout=15)
        assert r.status_code == 200, r.text
    assert r.json()["wake"] == []


def smart_install(target):
    r = requests.post(f"{API_URL}/api/v1/smart-install", headers=HEADERS, timeout=30,
                      json={"package": "demo-pkg", "targets": [target]})
    assert r.status_code == 200, r.text
    [created] = r.json()["results"]
    assert created["status"] == "created", created
    return created["jobId"]


def test_smart_install_waits_on_a_cluster_node(windows):
    """Smart install is a script job (Chocolatey's bootstrap plus the install) the server marks as an install: held"""
    hostname, node_uuid = node(cluster())
    job_id = smart_install(node_uuid)
    assert handed_out(hostname, job_id) == []
    [run] = job(job_id)["instances"]
    assert run["status"] == "pending" and run["waiting_reason"] == REASON
    assert run["waiting_detail"]["wait"] == "no_window"
    assert node_state(node_uuid)["install_window"]["waiting"] == 1
    windows(node_uuid)
    [sent] = handed_out(hostname, job_id)
    assert "choco" in json.dumps(sent)


def test_smart_install_on_an_ordinary_node_is_sent():
    hostname, node_uuid = node(None, prefix="cmw-plain")
    job_id = smart_install(hostname)
    assert len(handed_out(hostname, job_id)) == 1
    assert job(job_id)["instances"][0]["waiting_reason"] is None


def test_a_smart_install_holds_the_cluster(windows):
    """While one node runs a smart install, another node of its cluster waits for it"""
    shared = cluster()
    host_a, node_a = node(shared)
    host_b, node_b = node(shared)
    windows(node_a)
    windows(node_b)
    job_a = smart_install(node_a)
    [a] = handed_out(host_a, job_a)
    job_b = create_job(node_b, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
    assert handed_out(host_b, job_b) == []
    assert job(job_b)["instances"][0]["waiting_detail"]["busy_node"] == host_a
    finish(a["instanceId"])
    assert len(handed_out(host_b, job_b)) == 1


def test_a_user_script_is_not_held():
    """A script a user writes is the author's responsibility, also one that runs choco"""
    hostname, node_uuid = node(cluster())
    job_id = create_job(node_uuid, "run", {"command": "choco install demo-pkg -y"})
    assert len(handed_out(hostname, job_id)) == 1



def reconcile_job(node_uuid, packages):
    """A service of a class with these required packages, assigned to the node, reconciled: the job's id"""
    tag = uuid.uuid4().hex[:8]
    r = requests.post(f"{API_URL}/api/v1/service-classes", headers=HEADERS, timeout=10, json={
        "name": f"cmw-{tag}", "serviceType": "single", "requiredPackages": packages, "healthCheck": {}})
    assert r.status_code == 200, r.text
    r = requests.post(f"{API_URL}/api/v1/services", headers=HEADERS, timeout=10,
                      json={"name": f"cmw-svc-{tag}", "classId": r.json()["id"]})
    assert r.status_code == 200, r.text
    service_id = r.json()["id"]
    r = requests.post(f"{API_URL}/api/v1/services/{service_id}/nodes", headers=HEADERS, timeout=10,
                      json={"nodeId": node_uuid})
    assert r.status_code == 200, r.text
    r = requests.post(f"{API_URL}/api/v1/services/{service_id}/reconcile", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["jobs"][0]["jobId"]


def test_a_service_reconcile_that_installs_packages_waits(windows):
    """A service reconcile installs its class's required packages (Chocolatey/winget): held on a cluster node; one
    without packages only configures and is sent"""
    hostname, node_uuid = node(cluster())
    job_id = reconcile_job(node_uuid, ["demo-pkg"])
    plain_job = reconcile_job(node_uuid, [])
    sent = [str(j["jobId"]) for j in pending(hostname)]
    assert job_id not in sent and plain_job in sent
    assert job(job_id)["instances"][0]["waiting_reason"] == REASON
    windows(node_uuid)
    assert len(handed_out(hostname, job_id)) == 1


def test_c8_11_an_s2d_clusters_windows_updates_go_only_through_cluster_runs(windows):
    """C8-11 (decided 2026-12-20, 2026-12-23: Windows updates only): by default an S2D cluster's Windows updates wait for a
    cluster run, in an open window too, saying why; software goes in the window; an admin lets them go outside runs only with a reason (audited), or puts it back to the
    default"""
    shared = cluster()
    hostname, node_uuid = node(shared, allow=False)
    windows(node_uuid)
    job_id = windows_update(hostname, node_uuid)
    assert not handed_out(hostname, job_id)
    instance = job(job_id)["instances"][0]
    assert instance["waiting_reason"] == REASON and instance["waiting_detail"]["wait"] == "cluster_runs_only", instance
    software = reconcile_job(node_uuid, ["demo-pkg"])
    done = handed_out(hostname, software)
    assert len(done) == 1
    r = requests.post(f"{API_URL}/api/v1/jobs/instances/{done[0]['instanceId']}/result", headers=AGENT, timeout=10,
                      json={"success": True, "exitCode": 0, "stdout": ""})
    assert r.status_code == 200, r.text
    cid = cluster_uuid(shared["name"])
    state = requests.get(f"{API_URL}/api/v1/clusters/{cid}/runs-only", headers=HEADERS, timeout=10).json()
    assert (state["on"], state["set"]) == (True, None)
    # off needs a reason
    r = requests.put(f"{API_URL}/api/v1/clusters/{cid}/runs-only", headers=HEADERS, timeout=10, json={"on": False})
    assert r.status_code == 422, r.text
    allow_outside_runs(shared["name"])
    assert handed_out(hostname, job_id)
    audit = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, timeout=10,
                         params={"resource_type": "cluster_run_settings", "resource_id": str(cid)}).json()
    assert [(e["action"], e["details"]["after"], e["details"]["reason"]) for e in audit["entries"]] == [
        ("cluster_run.runs_only", False, "API test: about the maintenance windows")], audit
    # back to the default: on again
    r = requests.put(f"{API_URL}/api/v1/clusters/{cid}/runs-only", headers=HEADERS, timeout=10, json={"on": None})
    assert r.status_code == 200 and r.json()["on"] is True and r.json()["set"] is None, r.text


def test_q1_an_error_health_fault_holds_the_installs_a_warning_does_not(windows):
    """Q1 (round 10): a Health Service fault of PerceivedSeverity 6 (Critical/Error) holds every install of the S2D
    cluster, the waiting run names it; a Warning (5) does not"""
    def fault(severity):
        return {"name": "Microsoft.Health.FaultType.PhysicalDisk.FailedMedia", "faultId": "{f1}", "severity": severity,
                "severityName": str(severity), "blocks": False, "reason": "-", "description": "Disk 1003", "location": None,
                "recommendedActions": []}
    for severity, held in ((5, False), (6, True)):
        shared = cluster()
        shared["inventory"]["parts"]["faults"]["items"] = [fault(severity)]
        hostname, node_uuid = node(shared)
        windows(node_uuid)
        job_id = create_job(node_uuid, "install_package", {"packageId": str(uuid.uuid4()), "versionId": str(uuid.uuid4())})
        assert bool(handed_out(hostname, job_id)) is not held, severity
        if held:
            detail = job(job_id)["instances"][0]["waiting_detail"]
            assert detail["wait"] == "cluster_not_healthy", detail
            assert detail["problems"] == [{"c": "health_faults", "count": 1,
                                           "faults": "6: Microsoft.Health.FaultType.PhysicalDisk.FailedMedia (Disk 1003)"}], detail
