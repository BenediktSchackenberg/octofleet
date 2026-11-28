"""Windows system partitions (EFI, System Reserved, recovery) and WinRE: the agent's push is stored with
the hardware, returned for the node page, and the fleet Hardware page lists their own issues - not the
volume "disk full" ones."""
import os
import uuid

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}
API = f"{API_URL}/api/v1"


def test_system_partitions_and_winre():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = f"syspart-{uuid.uuid4().hex[:8]}"
    disks = {
        "physical": [{"model": "Virtual Disk", "deviceId": "0", "sizeGB": 127}],
        "volumes": [{"driveLetter": "C:", "volumeName": "Windows", "fileSystem": "NTFS", "sizeGB": 126, "freeGB": 60, "usedPercent": 52.4}],
        "systemPartitions": [
            {"role": "efi", "diskNumber": 0, "partitionNumber": 1, "fileSystem": "FAT32", "sizeMB": 100, "freeMB": 4, "usedPercent": 96, "holdsWinre": False},
            {"role": "recovery", "diskNumber": 0, "partitionNumber": 4, "fileSystem": "NTFS", "sizeMB": 750, "freeMB": 120, "usedPercent": 84, "holdsWinre": True},
        ],
        "winre": {"enabled": True, "location": "recovery", "diskNumber": 0, "partitionNumber": 4},
    }
    r = requests.post(f"{API}/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "hardware": {"cpu": {"name": "Test CPU", "cores": 2}, "disks": disks}})
    assert r.status_code == 200, r.text

    hw = requests.get(f"{API}/inventory/hardware/{hostname}", headers=HEADERS, timeout=10).json()["data"]
    assert [p["role"] for p in hw["disks"]["systemPartitions"]] == ["efi", "recovery"]
    assert hw["disks"]["winre"]["location"] == "recovery"

    fleet = requests.get(f"{API}/hardware/fleet", headers=HEADERS, timeout=30).json()
    mine = [i for i in fleet["issues"] if i["hostname"] == hostname]
    assert sorted(i["kind"] for i in mine) == ["recoveryLow", "systemPartitionFull"], mine
    assert next(i for i in mine if i["kind"] == "recoveryLow")["freeMB"] == 120
    # the partitions are no volumes: no "disk full" issue, and C: at 52 % has none either
    assert not any(i["kind"] == "volumeUsage" for i in mine)
