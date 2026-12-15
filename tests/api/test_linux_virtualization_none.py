"""Linux agents up to 0.5.6 reported a physical machine as hypervisor "none\\nnone" (systemd-detect-virt
prints "none" and exits 1; "|| echo none" added another). The server stores and returns such a report as
a physical machine: the node page showed "Source: Assigned by none none" and the disks as virtual."""
import os
import uuid

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}
API = f"{API_URL}/api/v1"


def _push(hostname, virtualization):
    r = requests.post(f"{API}/inventory/full", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname, "system": {"os": {"name": "Ubuntu 26.04 LTS"}},
        "hardware": {"cpu": {"name": "Test CPU", "cores": 4}, "ram": {"totalGB": 16, "usableGB": 15.4},
                     "disks": {"physical": [{"model": "NVMe SSD", "deviceId": f"/dev/nvme0n1-{hostname}",
                                             "sizeGB": 512, "isSsd": True}]},
                     "virtualization": virtualization}})
    assert r.status_code == 200, r.text
    return requests.get(f"{API}/inventory/hardware/{hostname}", headers=HEADERS, timeout=10).json()["data"]


def test_none_none_is_a_physical_machine_and_a_vm_keeps_its_hypervisor():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    laptop = f"lnx-none-{uuid.uuid4().hex[:8]}"
    vm = f"lnx-kvm-{uuid.uuid4().hex[:8]}"
    hw = _push(laptop, {"isVirtual": True, "hypervisor": "none\nnone", "manufacturer": "Example Computers"})
    assert hw["virtualization"] == {"isVirtual": False, "hypervisor": "", "manufacturer": "Example Computers"}
    hw = _push(vm, {"isVirtual": True, "hypervisor": "KVM", "manufacturer": "QEMU"})
    assert hw["virtualization"] == {"isVirtual": True, "hypervisor": "KVM", "manufacturer": "QEMU"}

    # the fleet's disk list: the laptop's SSD is a physical SSD, the VM's disk is virtual
    fleet = requests.get(f"{API}/hardware/fleet", headers=HEADERS, timeout=30).json()
    disks = {d["hostname"]: d for d in fleet["physicalDisks"] if d["hostname"] in (laptop, vm)}
    assert disks[laptop]["isVirtual"] is False
    assert disks[vm]["isVirtual"] is True
