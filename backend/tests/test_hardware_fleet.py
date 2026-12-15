"""Hardware fleet overview: disks of virtual machines, bus/interface type, structured issues."""
import json
import unittest
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from fastapi.testclient import TestClient

from auth import CurrentUser, get_current_user
from dependencies import get_db
from main import app


def _row(hostname, virtual, disks, bios=None):
    return {"node_id": uuid4(), "hostname": hostname, "cpu": {"name": "CPU"}, "ram": {}, "disks": disks,
            "gpu": [], "mainboard": {}, "bios": bios or {}, "virtualization": {"isVirtual": virtual}, "updated_at": None}


class HardwareFleetTests(unittest.TestCase):
    def tearDown(self):
        app.dependency_overrides.clear()

    def _fleet(self, rows, path="/api/v1/hardware/fleet"):
        conn = AsyncMock()
        conn.fetch.return_value = rows
        pool = MagicMock()
        pool.acquire.return_value.__aenter__.return_value = conn
        app.dependency_overrides[get_db] = lambda: pool
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(str(uuid4()), "viewer", ["hardware:read", "inventory:read"])
        client = TestClient(app, raise_server_exceptions=False)  # no "with": startup would connect to the database
        try:
            response = client.get(path)
        finally:
            client.close()
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_disks_of_virtual_machines_count_as_virtual(self):
        vm_disk = {"model": "Virtual Disk", "sizeGB": 127, "isSsd": False, "busType": None, "interfaceType": "SCSI"}
        ssd = {"model": "Samsung SSD", "sizeGB": 512, "isSsd": True, "busType": "NVMe", "healthStatus": "Healthy"}
        data = self._fleet([_row("vm", True, {"physical": [vm_disk]}), _row("pc", False, {"physical": [ssd]})])
        self.assertEqual(data["diskTypes"], {"ssd": 1, "hdd": 0, "virtual": 1, "unknown": 0})
        disks = {d["hostname"]: d for d in data["physicalDisks"]}
        self.assertTrue(disks["vm"]["isVirtual"])
        self.assertEqual(disks["vm"]["interfaceType"], "SCSI")
        self.assertFalse(disks["pc"]["isVirtual"])
        # a VM disk without a health status is "virtual" (no SMART), not "unknown"
        self.assertEqual(data["physicalDiskHealth"]["virtual"], 1)
        self.assertEqual(data["physicalDiskHealth"]["unknown"], 0)
        self.assertEqual(disks["vm"]["health"], "virtual")
        self.assertEqual(disks["pc"]["health"], "healthy")

    def test_linux_physical_machine_reported_as_hypervisor_none_none_is_not_virtual(self):
        # Linux agents up to 0.5.6: systemd-detect-virt printed "none" and "|| echo none" added another
        laptop = _row("laptop", True, {"physical": [{"model": "NVMe SSD", "deviceId": "/dev/nvme0n1", "isSsd": True,
                                                     "healthStatus": "PASSED"}]})
        laptop["virtualization"] = json.dumps({"isVirtual": True, "hypervisor": "none\nnone", "manufacturer": "LENOVO"})
        data = self._fleet([laptop])
        self.assertEqual(data["diskTypes"], {"ssd": 1, "hdd": 0, "virtual": 0, "unknown": 0})
        self.assertFalse(data["physicalDisks"][0]["isVirtual"])

    def test_hyper_v_health_is_kept_and_physical_disk_without_status_is_unknown(self):
        hyperv = {"model": "Microsoft Virtual Disk", "deviceId": "\\\\.\\PHYSICALDRIVE0", "healthStatus": "Healthy"}
        hdd = {"model": "WDC", "deviceId": "/dev/sdb", "isSsd": False}
        data = self._fleet([_row("win", True, {"physical": [hyperv]}), _row("pc", False, {"physical": [hdd]})])
        self.assertEqual(data["physicalDiskHealth"],
                         {"healthy": 1, "warning": 0, "unhealthy": 0, "virtual": 0, "unknown": 1})
        self.assertEqual({d["deviceId"] for d in data["physicalDisks"]}, {"\\\\.\\PHYSICALDRIVE0", "/dev/sdb"})

    def test_zram_loop_and_ram_devices_are_not_disks(self):
        disks = {"physical": [
            {"model": "Virtual Disk", "deviceId": "/dev/sda", "sizeGB": 127},
            {"model": "zram0", "deviceId": "/dev/zram0", "sizeGB": 3.8},
            {"model": "loop3", "deviceId": "/dev/loop3", "sizeGB": 0.1},
            {"model": "zram1", "sizeGB": 1},  # old report without deviceId
        ]}
        data = self._fleet([_row("cachy", True, disks)])
        self.assertEqual([d["deviceId"] for d in data["physicalDisks"]], ["/dev/sda"])
        self.assertEqual(data["diskTypes"]["virtual"], 1)
        self.assertEqual(sum(data["physicalDiskHealth"].values()), 1)

    def test_a_device_mounted_several_times_counts_once(self):
        sub = {"volumeName": "/dev/sda2", "fileSystem": "btrfs", "sizeGB": 1024, "freeGB": 512, "usedPercent": 50}
        volumes = [dict(sub, driveLetter=m) for m in ("/", "/home", "/root", "/srv", "/var/log")]
        volumes.append({"volumeName": "/dev/sda1", "driveLetter": "/boot", "sizeGB": 1024, "freeGB": 1024,
                        "usedPercent": 0})
        windows = [{"volumeName": "data", "driveLetter": "D:", "sizeGB": 1024, "freeGB": 0, "usedPercent": 100},
                   {"volumeName": "data", "driveLetter": "E:", "sizeGB": 1024, "freeGB": 0, "usedPercent": 100}]
        data = self._fleet([_row("cachy", True, {"volumes": volumes}), _row("win", False, {"volumes": windows})])
        self.assertEqual(data["storage"], {"totalTB": 4.0, "usedTB": 2.5, "usedPercent": 62.5})
        self.assertEqual(sorted(i["drive"] for i in data["issues"]), ["D:", "E:"])

    def test_the_inventory_fleet_route_uses_the_same_rules(self):
        disks = {"physical": [{"model": "Virtual Disk", "deviceId": "/dev/sda"}, {"model": "zram0", "deviceId": "/dev/zram0"}],
                 "volumes": [{"volumeName": "/dev/sda2", "driveLetter": m, "sizeGB": 1024, "freeGB": 0, "usedPercent": 0}
                             for m in ("/", "/home")]}
        row = {"node_id": "n1", "hostname": "cachy", "cpu": None, "ram": None, "disks": json.dumps(disks), "updated_at": None}
        data = self._fleet([row], "/api/v1/inventory/hardware/fleet")
        self.assertEqual(len(data["physicalDisks"]), 1)
        self.assertEqual(data["storage"]["totalTB"], 1.0)

    def test_full_volume_is_reported_in_english_with_structured_fields(self):
        volume = {"driveLetter": "C:", "sizeGB": 100, "freeGB": 4, "usedPercent": 96}
        data = self._fleet([_row("pc", False, {"volumes": [volume]})])
        issue = data["issues"][0]
        self.assertEqual(issue["kind"], "volumeUsage")
        self.assertEqual((issue["drive"], issue["usedPercent"], issue["severity"]), ("C:", 96, "critical"))
        self.assertEqual(issue["issue"], "Drive C: is 96% full")

    def test_windows_system_partitions_have_their_own_rules(self):
        disks = {"volumes": [{"driveLetter": "C:", "sizeGB": 100, "freeGB": 50, "usedPercent": 50}],
                 "systemPartitions": [
                     {"role": "efi", "sizeMB": 100, "freeMB": 5, "usedPercent": 95},
                     {"role": "recovery", "sizeMB": 750, "freeMB": 120, "usedPercent": 84, "holdsWinre": True},
                     {"role": "recovery", "sizeMB": 600, "freeMB": 30, "usedPercent": 95, "holdsWinre": False}],
                 "winre": {"enabled": True, "location": "recovery", "diskNumber": 0, "partitionNumber": 4}}
        data = self._fleet([_row("pc", False, disks)])
        kinds = sorted((i["kind"], i.get("partition")) for i in data["issues"])
        # the 95 % full recovery partition without WinRE is normal; no volume issue for the partitions
        self.assertEqual(kinds, [("recoveryLow", "recovery"), ("systemPartitionFull", "efi")])
        low = next(i for i in data["issues"] if i["kind"] == "recoveryLow")
        self.assertEqual((low["freeMB"], low["hostname"], low["severity"]), (120, "pc", "warning"))
        self.assertEqual(low["issue"], "Recovery partition has 120 MB free (WinRE updates need 250 MB)")
        full = next(i for i in data["issues"] if i["kind"] == "systemPartitionFull")
        self.assertEqual(full["issue"], "EFI system partition is 95% full")
        # the partitions do not count as storage
        self.assertEqual(data["storage"]["totalTB"], round(100 / 1024, 2))

    def test_winre_disabled_and_unknown_location(self):
        disks = {"systemPartitions": [{"role": "recovery", "sizeMB": 500, "freeMB": 80, "usedPercent": 84}],
                 "winre": {"enabled": False}}
        kinds = [i["kind"] for i in self._fleet([_row("pc", False, disks)])["issues"]]
        self.assertEqual(kinds, ["winreDisabled"])  # disabled: its partition's space does not matter
        disks["winre"] = {"enabled": True, "location": None}
        kinds = [i["kind"] for i in self._fleet([_row("pc", False, disks)])["issues"]]
        self.assertEqual(kinds, ["recoveryLow"])  # enabled, place unknown: every recovery partition counts
        disks["winre"] = {"enabled": True, "location": "windows"}
        self.assertEqual(self._fleet([_row("pc", False, disks)])["issues"], [])  # WinRE on C:


    def test_uefi_without_an_efi_partition(self):
        recovery = {"role": "recovery", "sizeMB": 1024, "freeMB": 400, "usedPercent": 61, "holdsWinre": True}
        disks = {"systemPartitions": [recovery], "winre": {"enabled": True, "location": "recovery"}}
        issues = self._fleet([_row("pc", False, disks, {"isUefi": True})])["issues"]
        self.assertEqual([(i["kind"], i["severity"]) for i in issues], [("efiMissing", "critical")])
        self.assertEqual(issues[0]["issue"], "UEFI system without an EFI system partition (boot and Secure Boot updates need it)")
        # with an ESP, on legacy BIOS, or without a partition list (older agent): nothing
        disks["systemPartitions"] = [{"role": "efi", "sizeMB": 100, "freeMB": 60, "usedPercent": 40}, recovery]
        self.assertEqual(self._fleet([_row("pc", False, disks, {"isUefi": True})])["issues"], [])
        disks["systemPartitions"] = [recovery]
        self.assertEqual(self._fleet([_row("pc", False, disks, {"isUefi": False})])["issues"], [])
        self.assertEqual(self._fleet([_row("pc", False, {"volumes": []}, {"isUefi": True})])["issues"], [])


    def test_msr_missing_and_several_only_from_new_agents(self):
        efi = {"role": "efi", "diskNumber": 0, "sizeMB": 100, "freeMB": 60, "usedPercent": 40}
        msr = {"role": "msr", "diskNumber": 0, "sizeMB": 16}
        disks = {"systemPartitionsVersion": 2, "systemPartitions": [efi]}
        issues = self._fleet([_row("pc", False, disks, {"isUefi": True})])["issues"]
        self.assertEqual([(i["kind"], i["severity"], i["diskNumber"]) for i in issues], [("msrMissing", "warning", 0)])
        self.assertEqual(issues[0]["issue"], "GPT system disk 0 has no Microsoft Reserved Partition (MSR)")
        # one MSR is right; two (as on one test server) is a note; an MSR on another disk does not count
        disks["systemPartitions"] = [msr, efi, dict(msr)]
        issues = self._fleet([_row("pc", False, disks, {"isUefi": True})])["issues"]
        self.assertEqual([(i["kind"], i["severity"], i["count"]) for i in issues], [("msrMultiple", "info", 2)])
        disks["systemPartitions"] = [efi, msr]
        self.assertEqual(self._fleet([_row("pc", False, disks, {"isUefi": True})])["issues"], [])
        disks["systemPartitions"] = [efi, {**msr, "diskNumber": 1}]
        self.assertEqual([i["kind"] for i in self._fleet([_row("pc", False, disks, {"isUefi": True})])["issues"]], ["msrMissing"])
        # an older agent does not list MSRs: no MSR rule
        self.assertEqual(self._fleet([_row("pc", False, {"systemPartitions": [efi]}, {"isUefi": True})])["issues"], [])

    def test_secure_boot_issues_are_listed_with_the_partitions(self):
        row = _row("pc", False, {"volumes": []}, {"isUefi": True})
        row.update(secure_boot=True, secure_boot_certs={"kek2023": False, "windowsUefiCa2023": False, "uefiCa2023Status": "NotStarted"})
        issues = self._fleet([row])["issues"]
        self.assertEqual([(i["kind"], i["hostname"]) for i in issues], [("secureBootCerts2011", "pc")])
        self.assertTrue(issues[0]["issue"].startswith("Secure Boot has only the 2011 certificates"))
        row.update(secure_boot_certs='{"kek2023": true, "windowsUefiCa2023": true, "uefiCa2023Status": "Updated"}')
        self.assertEqual(self._fleet([row])["issues"], [])  # stored as JSON text: read the same


if __name__ == "__main__":
    unittest.main()
