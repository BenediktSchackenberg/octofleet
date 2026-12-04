"""Provisioning tasks: creating one was a 500 - the database type platform_type had (windows, linux, macos)
from schema-full.sql while the templates, the page and the VM creation use hyperv-gen2, kvm-libvirt, ...;
the task table also lacked the columns the routes read and the event table they write. An unknown platform
is a 400 that lists the allowed values."""
import os
import random
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")


def _headers():
    return {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}


def _mac():
    return "02:" + ":".join(f"{random.randint(0, 255):02X}" for _ in range(5))


@pytest.fixture
def image_and_template():
    name = f"api-prov-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API_URL}/api/v1/provisioning/images", headers=_headers(), timeout=10, json={
        "name": name, "display_name": f"API {name}", "wim_path": "/images/api.wim", "os_type": "windows-server"})
    assert r.status_code == 200, r.text
    r = requests.post(f"{API_URL}/api/v1/provisioning/templates", headers=_headers(), timeout=10, json={
        "platform": "kvm-libvirt", "display_name": "KVM/QEMU (libvirt)", "ipxe_template": "#!ipxe\nboot"})
    created = r.status_code == 200
    assert created or (r.status_code == 400 and "already exists" in r.text), r.text
    yield name
    if created:
        requests.delete(f"{API_URL}/api/v1/provisioning/templates/kvm-libvirt", headers=_headers(), timeout=10)


def test_create_list_get_delete_a_task(image_and_template):
    mac = _mac()
    r = requests.post(f"{API_URL}/api/v1/provisioning/tasks", headers=_headers(), timeout=10, json={
        "mac_address": mac.lower().replace(":", "-"), "hostname": "API-PROV-01", "platform": "kvm-libvirt",
        "image_name": image_and_template})
    assert r.status_code == 200, r.text
    task = r.json()
    assert task["mac_address"] == mac and task["platform"] == "kvm-libvirt" and task["status"] == "pending"
    assert task["image_name"] == image_and_template and task["current_step"] == 0 and task["progress_percent"] == 0
    r = requests.get(f"{API_URL}/api/v1/provisioning/tasks", headers=_headers(), timeout=10)
    assert r.status_code == 200, r.text
    assert any(t["id"] == task["id"] for t in r.json())
    r = requests.get(f"{API_URL}/api/v1/provisioning/tasks/{task['id']}", headers=_headers(), timeout=10)
    assert r.status_code == 200 and r.json()["hostname"] == "API-PROV-01", r.text
    # a second active task for the same MAC
    r = requests.post(f"{API_URL}/api/v1/provisioning/tasks", headers=_headers(), timeout=10, json={
        "mac_address": mac, "platform": "kvm-libvirt", "image_name": image_and_template})
    assert r.status_code == 409, r.text
    r = requests.delete(f"{API_URL}/api/v1/provisioning/tasks/{task['id']}", headers=_headers(), timeout=10)
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("platform", ["windows", "hyperv-gen1", "", "KVM-LIBVIRT", "x' OR '1'='1"])
def test_unknown_platform_is_a_400_with_the_allowed_values(image_and_template, platform):
    r = requests.post(f"{API_URL}/api/v1/provisioning/tasks", headers=_headers(), timeout=10, json={
        "mac_address": _mac(), "platform": platform, "image_name": image_and_template})
    assert r.status_code == 400, r.text
    assert "hyperv-gen2, kvm-libvirt, vmware, baremetal-uefi, baremetal-bios" in r.json()["detail"]
    r = requests.post(f"{API_URL}/api/v1/provisioning/templates", headers=_headers(), timeout=10, json={
        "platform": platform or "?", "display_name": "x", "ipxe_template": "#!ipxe"})
    assert r.status_code == 400 and "Allowed:" in r.json()["detail"], r.text


def test_template_paths_check_the_platform():
    for method in ("put", "delete"):
        r = getattr(requests, method)(f"{API_URL}/api/v1/provisioning/templates/windows", headers=_headers(), timeout=10,
                                      **({"json": {"notes": "x"}} if method == "put" else {}))
        assert r.status_code == 400 and "Allowed:" in r.json()["detail"], (method, r.text)


def test_needs_a_user():
    r = requests.post(f"{API_URL}/api/v1/provisioning/tasks", timeout=10, json={
        "mac_address": _mac(), "platform": "kvm-libvirt", "image_name": "x"})
    assert r.status_code in (401, 403), r.text


@pytest.mark.parametrize("method", ["get", "delete"])
def test_malformed_task_id_is_a_404(method):
    r = getattr(requests, method)(f"{API_URL}/api/v1/provisioning/tasks/not-a-uuid", headers=_headers(), timeout=10)
    assert r.status_code == 404, r.text


def test_image_delete_deactivates_an_image_in_use_and_deletes_a_free_one(image_and_template):
    """The in-use check counted provisioning_tasks.image_name, a column the table does not have: every image
    delete was a 500. An image a task points to is deactivated, a free one deleted; update works."""
    images = requests.get(f"{API_URL}/api/v1/provisioning/images", headers=_headers(), timeout=10).json()
    image_id = next(i["id"] for i in images if i["name"] == image_and_template)
    # update and the soft delete set updated_at, a column the image table lacked (both were a 500)
    r = requests.put(f"{API_URL}/api/v1/provisioning/images/{image_id}", headers=_headers(), timeout=10,
                     json={"display_name": "API renamed"})
    assert r.status_code == 200 and r.json()["display_name"] == "API renamed", r.text
    r = requests.post(f"{API_URL}/api/v1/provisioning/tasks", headers=_headers(), timeout=10, json={
        "mac_address": _mac(), "platform": "kvm-libvirt", "image_name": image_and_template})
    assert r.status_code == 200, r.text
    task_id = r.json()["id"]
    r = requests.delete(f"{API_URL}/api/v1/provisioning/images/{image_id}", headers=_headers(), timeout=10)
    assert r.status_code == 200 and r.json()["status"] == "deactivated", r.text
    requests.delete(f"{API_URL}/api/v1/provisioning/tasks/{task_id}", headers=_headers(), timeout=10)
    r = requests.delete(f"{API_URL}/api/v1/provisioning/images/{image_id}", headers=_headers(), timeout=10)
    assert r.status_code == 200 and r.json()["status"] == "deleted", r.text
    r = requests.delete(f"{API_URL}/api/v1/provisioning/images/{image_id}", headers=_headers(), timeout=10)
    assert r.status_code == 404, r.text


@pytest.mark.parametrize("method", ["put", "delete"])
def test_malformed_image_id_is_a_404(method):
    r = getattr(requests, method)(f"{API_URL}/api/v1/provisioning/images/not-a-uuid", headers=_headers(), timeout=10,
                                  json={"display_name": "x"})
    assert r.status_code == 404, r.text
