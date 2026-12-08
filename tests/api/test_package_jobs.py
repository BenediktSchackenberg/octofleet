"""Package jobs: repository packages for Linux nodes, software library installers for Windows nodes.

- Creating a job checks a repository payload ({"source": "repository", "packageNames": [...],
  "allowDependents": bool}): 1 to 50 plain package names, a boolean allowDependents; update_package and
  uninstall_package need source "repository" (400 otherwise).
- The job poll sends a repository job to a Linux node unchanged and a library install to a Windows node as
  its PowerShell command; the other combinations are not sent - the run fails on the server with the
  reason (no PowerShell for a Linux node).
"""
import json
import os
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}


def push(hostname, os_name):
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "system": {"os": {"name": os_name}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["id"]


@pytest.fixture(scope="module")
def nodes():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    tag = uuid.uuid4().hex[:8]
    linux_host, win_host = f"pkg-linux-{tag}", f"pkg-win-{tag}"
    return ((linux_host, push(linux_host, "Rocky Linux 9.6 (Blue Onyx)")),
            (win_host, push(win_host, "Microsoft Windows Server 2025 Standard")))


@pytest.fixture(scope="module")
def library_version():
    """A software library package with one version (a Windows installer with a download URL)."""
    r = requests.post(f"{API_URL}/api/v1/packages", headers=ADMIN, timeout=10,
                      json={"name": f"pkgjob-{uuid.uuid4().hex[:8]}", "displayName": "Package job test"})
    assert r.status_code == 200, r.text
    package_id = r.json()["id"]
    r = requests.post(f"{API_URL}/api/v1/packages/{package_id}/versions", headers=ADMIN, timeout=10,
                      json={"version": "1.0", "filename": "setup.msi", "downloadUrl": "https://example.test/setup.msi"})
    assert r.status_code == 200, r.text
    yield package_id, r.json()["id"]
    requests.delete(f"{API_URL}/api/v1/packages/{package_id}", headers=ADMIN, timeout=10)


def create(node_uuid, command_type, command_data):
    return requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
        "name": f"package job test {uuid.uuid4().hex[:6]}", "targetType": "device", "targetId": node_uuid,
        "commandType": command_type, "commandData": command_data})


def created(node_uuid, command_type, command_data):
    r = create(node_uuid, command_type, command_data)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def poll(hostname):
    r = requests.get(f"{API_URL}/api/v1/jobs/pending/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return {str(j["jobId"]): j for j in r.json()["jobs"]}


def job(job_id):
    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def repo(names, **extra):
    return {"source": "repository", "packageNames": names, **extra}


# --- validation on creation -----------------------------------------------------------------------------

@pytest.mark.parametrize("command_type,command_data,detail", [
    ("install_package", repo([]), "nonempty list"),
    ("install_package", {"source": "repository"}, "nonempty list"),
    ("install_package", repo("tree"), "nonempty list"),
    ("install_package", repo(["tree", 3]), "as strings"),
    ("install_package", repo(["tree; rm -rf /"]), "not a plain package name"),
    ("install_package", repo(["-y"]), "not a plain package name"),
    ("install_package", repo(["a b"]), "not a plain package name"),
    ("install_package", repo(["x" * 201]), "not a plain package name"),
    ("install_package", repo([f"p{i}" for i in range(51)]), "at most 50"),
    ("install_package", {"source": "winget", "packageNames": ["tree"]}, "source"),
    ("uninstall_package", repo(["tree"], allowDependents="yes"), "allowDependents"),
    ("uninstall_package", {"packageNames": ["tree"]}, "source"),
    ("update_package", {"packageId": "x", "versionId": "y"}, "source"),
    ("update_package", "tree", "an object"),
])
def test_create_refuses_a_bad_package_payload(nodes, command_type, command_data, detail):
    (_, linux), _ = nodes
    r = create(linux, command_type, command_data)
    assert r.status_code == 400, r.text
    assert detail in r.json()["detail"]


def test_create_stores_the_names_once(nodes):
    (_, linux), _ = nodes
    job_id = created(linux, "uninstall_package", repo(["tree", "htop", "tree", "python3.11", "lib:i386"],
                                                      allowDependents=True))
    data = job(job_id)["command_data"]
    assert data["packageNames"] == ["tree", "htop", "python3.11", "lib:i386"]
    assert data["allowDependents"] is True and data["source"] == "repository"


def test_a_library_install_without_source_is_created_as_before(nodes, library_version):
    _, (_, win) = nodes
    package_id, version_id = library_version
    created(win, "install_package", {"packageId": package_id, "versionId": version_id, "packageName": "Package job test"})


# --- the job poll ---------------------------------------------------------------------------------------

def test_a_repository_job_goes_to_a_linux_node_unchanged(nodes):
    (linux_host, linux), _ = nodes
    sent = {}
    for command_type in ("install_package", "update_package", "uninstall_package"):
        sent[command_type] = created(linux, command_type, repo(["tree", "htop"], allowDependents=False))
    jobs = poll(linux_host)
    for command_type, job_id in sent.items():
        handed = jobs[job_id]
        assert handed["commandType"] == command_type
        assert json.loads(handed["commandPayload"]) == repo(["tree", "htop"], allowDependents=False)
        assert job(job_id)["instances"][0]["status"] == "queued"


def test_a_library_install_is_not_sent_to_a_linux_node(nodes, library_version):
    (linux_host, linux), _ = nodes
    package_id, version_id = library_version
    job_id = created(linux, "install_package", {"packageId": package_id, "versionId": version_id})
    jobs = poll(linux_host)
    assert job_id not in jobs  # no PowerShell for the Linux agent
    assert not any("powershell" in json.dumps(j).lower() for j in jobs.values())
    run = job(job_id)["instances"][0]
    assert run["status"] == "failed"
    assert "software library installers are Windows installers" in run["error_message"]
    assert job_id not in poll(linux_host)  # failed, not handed out later


def test_a_library_install_without_a_version_is_not_sent_to_a_linux_node(nodes):
    (linux_host, linux), _ = nodes
    job_id = created(linux, "install_package", {"packageName": "7-Zip"})
    assert job_id not in poll(linux_host)
    assert job(job_id)["instances"][0]["status"] == "failed"


def test_a_repository_job_is_not_sent_to_a_windows_node(nodes):
    _, (win_host, win) = nodes
    job_id = created(win, "install_package", repo(["tree"]))
    assert job_id not in poll(win_host)
    run = job(job_id)["instances"][0]
    assert run["status"] == "failed"
    assert "for Linux nodes" in run["error_message"]


def test_a_library_install_goes_to_a_windows_node_as_powershell(nodes, library_version):
    _, (win_host, win) = nodes
    package_id, version_id = library_version
    job_id = created(win, "install_package", {"packageId": package_id, "versionId": version_id})
    handed = poll(win_host)[job_id]
    assert handed["commandType"] == "run"
    command = json.loads(handed["commandPayload"])["command"]
    assert command[0] == "powershell" and "https://example.test/setup.msi" in command[-1]


def test_the_refusal_is_in_the_job_log(nodes):
    _, (win_host, win) = nodes
    job_id = created(win, "uninstall_package", repo(["tree"]))
    poll(win_host)
    instance_id = job(job_id)["instances"][0]["id"]
    r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}/instances/{instance_id}/logs", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert "for Linux nodes" in json.dumps(r.json())


def test_a_group_job_goes_to_each_node_by_its_os(nodes):
    (linux_host, linux), (win_host, win) = nodes
    r = requests.post(f"{API_URL}/api/v1/groups", headers=ADMIN, timeout=10,
                      json={"name": f"pkg-group-{uuid.uuid4().hex[:8]}"})
    assert r.status_code in (200, 201), r.text
    group_id = r.json()["group"]["id"]
    try:
        r = requests.post(f"{API_URL}/api/v1/groups/{group_id}/members", headers=ADMIN, timeout=10,
                          json={"nodeIds": [linux, win]})
        assert r.status_code in (200, 201), r.text
        r = requests.post(f"{API_URL}/api/v1/jobs", headers=HEADERS, timeout=10, json={
            "name": "package job group test", "targetType": "group", "targetId": group_id,
            "commandType": "install_package", "commandData": repo(["tree"])})
        assert r.status_code == 200, r.text
        job_id = r.json()["id"]
        assert r.json()["instances"] == 2
        assert job_id in poll(linux_host)
        assert job_id not in poll(win_host)
        states = {i["node_uuid"]: i["status"] for i in job(job_id)["instances"]}
        assert states == {linux: "queued", win: "failed"}
    finally:
        requests.delete(f"{API_URL}/api/v1/groups/{group_id}", headers=ADMIN, timeout=10)
