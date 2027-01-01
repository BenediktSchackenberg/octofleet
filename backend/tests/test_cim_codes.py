"""C9-4: every CIM/WMI code the backend decides by (cim_codes/), pinned to the vendor's table. The test data is the table as
text, copied from the Microsoft page (or, where the page has no table, Windows' own class definition read on the lab) -
never the constants themselves. Round 8's agent had In Maintenance Mode as 0xD012; Windows says 0xD016."""
from cim_codes import mscluster_node as cluster_node
from cim_codes import mscluster_resource as cluster_resource
from cim_codes import mscluster_resource_group as resource_group
from cim_codes import mscluster_shared_volume as shared_volume
from cim_codes import msft_physical_disk as physical_disk
from cim_codes import msft_storage_diagnose_result as diagnose_result
from cim_codes import msft_storage_job as storage_job
from cim_codes import msft_storage_pool as storage_pool
from cim_codes import msft_virtual_disk as virtual_disk

# https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-physicaldisk (and msft-virtualdisk,
# msft-storagepool): HealthStatus
HEALTH = "0 Healthy, 1 Warning, 2 Unhealthy, 5 Unknown"
# MSFT_PhysicalDisk.OperationalStatus: no table on the doc page; Windows' ValueMap read on a lab node (2026-12-20)
PHYSICAL_DISK_STATUS = (
    "0 Unknown, 1 Other, 2 OK, 3 Degraded, 4 Stressed, 5 Predictive Failure, 6 Error, 7 Non-Recoverable Error, 8 Starting, "
    "9 Stopping, 10 Stopped, 11 In Service, 12 No Contact, 13 Lost Communication, 14 Aborted, 15 Dormant, "
    "16 Supporting Entity in Error, 17 Completed, 18 Power Mode, 19 Relocating, 0xD004 Failed Media, 0xD005 Split, "
    "0xD006 Stale Metadata, 0xD007 IO Error, 0xD008 Unrecognized Metadata, 0xD015 Removing From Pool, "
    "0xD016 In Maintenance Mode, 0xD017 Updating Firmware, 0xD018 Device Hardware Error, 0xD019 Not Usable, "
    "0xD01A Transient Error, 0xD01C Starting Maintenance Mode, 0xD01D Stopping Maintenance Mode, 0xD025 Threshold Exceeded, "
    "0xD026 Abnormal Latency")
# https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-virtualdisk
VIRTUAL_DISK_STATUS = (
    "0 Unknown, 1 Other, 2 OK, 3 Degraded, 4 Stressed, 5 Predictive Failure, 6 Error, 7 Non-Recoverable Error, 8 Starting, "
    "9 Stopping, 10 Stopped, 11 In Service, 12 No Contact, 13 Lost Communication, 14 Aborted, 15 Dormant, "
    "16 Supporting Entity in Error, 17 Completed, 18 Power Mode, 19 Relocating, 0xD002 Detached, 0xD003 Incomplete")
# https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagejob
JOB_STATE = ("2 New, 3 Starting, 4 Running, 5 Suspended, 6 Shutting Down, 7 Completed, 8 Terminated, 9 Killed, 10 Exception, "
             "11 Service, 12 Query Pending")
# https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-node
NODE_STATE = "-1 Unknown, 0 Up, 1 Down, 2 Paused, 3 Joining"
NODE_DRAIN_STATUS = "0 Not Initiated, 1 In Progress, 2 Completed, 3 Failed"
# https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-resourcegroup
GROUP_STATE = "-1 Unknown, 0 Online, 1 Offline, 2 Failed, 3 Partial Online, 4 Pending"
# https://learn.microsoft.com/en-us/windows/win32/api/clusapi/ne-clusapi-clusgroup_type; 123/124 declared without a
# value, matched by the live inventory (SDDC Group 123, User Manager Group 124)
GROUP_TYPE = ("1 ClusGroupTypeCoreCluster, 2 ClusGroupTypeAvailableStorage, 111 ClusGroupTypeVirtualMachine, "
              "117 ClusGroupTypeClusterUpdateAgent, 123 ClusGroupTypeCoreSddc, 124 ClusGroupTypeUserManager")
# https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-resource
RESOURCE_STATE = ("-1 Unknown, 0 Inherited, 1 Initializing, 2 Online, 3 Offline, 4 Failed, 128 Pending, 129 Online Pending, "
                  "130 Offline Pending")
# https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-clustersharedvolume
CSV_FAULT_STATE = "0 No Faults, 1 Redirected Access, 2 No Access, 4 In Maintenance"
# Q1: https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagediagnoseresult (PerceivedSeverity)
DIAGNOSE_SEVERITY = "0 Unknown, 2 Information, 3 Degraded/Warning, 4 Minor, 5 Major, 6 Critical, 7 Fatal/NonRecoverable"
# https://learn.microsoft.com/en-us/azure/azure-local/manage/health-service-faults:
# "PerceivedSeverity = { 4, 5, 6 } = { "Informational", "Warning", and "Error" }"
FAULT_PAGE_SEVERITY = "4 Informational, 5 Warning, 6 Error"


def table(text: str) -> dict:
    """'0 Unknown, 0xD016 In Maintenance Mode' -> name -> code"""
    out = {}
    for entry in text.split(", "):
        code, name = entry.split(" ", 1)
        out[name] = int(code, 16) if code.startswith("0x") else int(code)
    return out


def test_physical_disk():
    t = table(PHYSICAL_DISK_STATUS)
    assert physical_disk.OK == t["OK"]
    assert physical_disk.LOST_COMMUNICATION == t["Lost Communication"]
    assert physical_disk.IN_MAINTENANCE == t["In Maintenance Mode"] == 53270  # the lab's drained node read 53270
    assert physical_disk.STARTING_MAINTENANCE == t["Starting Maintenance Mode"]
    assert physical_disk.STOPPING_MAINTENANCE == t["Stopping Maintenance Mode"]
    assert sorted(physical_disk.MAINTENANCE) == sorted(
        [t["Starting Maintenance Mode"], t["In Maintenance Mode"], t["Stopping Maintenance Mode"]])


def test_virtual_disk():
    t = table(VIRTUAL_DISK_STATUS)
    assert (virtual_disk.OK, virtual_disk.DEGRADED, virtual_disk.IN_SERVICE, virtual_disk.DETACHED, virtual_disk.INCOMPLETE) == (
        t["OK"], t["Degraded"], t["In Service"], t["Detached"], t["Incomplete"])


def test_health_of_every_storage_class():
    t = table(HEALTH)
    for module in (physical_disk, virtual_disk, storage_pool):
        assert (module.HEALTHY, module.WARNING, module.UNHEALTHY, module.UNKNOWN) == (
            t["Healthy"], t["Warning"], t["Unhealthy"], t["Unknown"]), module.__name__
    # the pool's worst-first order covers every documented value
    assert set(storage_pool.SEVERITY) == set(t.values())


def test_health_fault_severity():
    t, page = table(DIAGNOSE_SEVERITY), table(FAULT_PAGE_SEVERITY)
    assert {v: k for k, v in t.items()} == diagnose_result.NAMES
    assert {v: k for k, v in page.items()} == diagnose_result.FAULT_PAGE_NAMES
    assert (diagnose_result.CRITICAL, diagnose_result.FATAL, diagnose_result.UNKNOWN) == (t["Critical"], t["Fatal/NonRecoverable"], t["Unknown"])
    assert page["Error"] == t["Critical"]
    # Error/Critical (and worse, unknown, undocumented) holds; the documented Information..Major (Warning) do not
    assert [c for c in range(65536) if not diagnose_result.blocks(c)] == [t["Information"], t["Degraded/Warning"], t["Minor"], t["Major"]]
    assert all(not diagnose_result.blocks(c) for name, c in page.items() if name != "Error")
    assert diagnose_result.blocks(None) and diagnose_result.blocks(True) and diagnose_result.blocks("5")


def test_storage_job():
    t = table(JOB_STATE)
    for name, value in [("New", storage_job.NEW), ("Starting", storage_job.STARTING), ("Running", storage_job.RUNNING),
                        ("Suspended", storage_job.SUSPENDED), ("Shutting Down", storage_job.SHUTTING_DOWN),
                        ("Completed", storage_job.COMPLETED), ("Terminated", storage_job.TERMINATED),
                        ("Killed", storage_job.KILLED), ("Exception", storage_job.EXCEPTION), ("Service", storage_job.SERVICE),
                        ("Query Pending", storage_job.QUERY_PENDING)]:
        assert value == t[name], name


def test_cluster_node():
    t = table(NODE_STATE)
    assert (cluster_node.UNKNOWN, cluster_node.UP, cluster_node.DOWN, cluster_node.PAUSED, cluster_node.JOINING) == (
        t["Unknown"], t["Up"], t["Down"], t["Paused"], t["Joining"])
    d = table(NODE_DRAIN_STATUS)
    assert (cluster_node.DRAIN_NOT_INITIATED, cluster_node.DRAIN_IN_PROGRESS, cluster_node.DRAIN_COMPLETED,
            cluster_node.DRAIN_FAILED) == (d["Not Initiated"], d["In Progress"], d["Completed"], d["Failed"])


def test_cluster_group():
    t = table(GROUP_STATE)
    assert (resource_group.UNKNOWN, resource_group.ONLINE, resource_group.OFFLINE, resource_group.FAILED,
            resource_group.PARTIAL_ONLINE, resource_group.PENDING) == (
        t["Unknown"], t["Online"], t["Offline"], t["Failed"], t["Partial Online"], t["Pending"])
    g = table(GROUP_TYPE)
    assert (resource_group.CORE_CLUSTER, resource_group.AVAILABLE_STORAGE, resource_group.VIRTUAL_MACHINE,
            resource_group.CLUSTER_UPDATE_AGENT, resource_group.CORE_SDDC, resource_group.USER_MANAGER) == (
        g["ClusGroupTypeCoreCluster"], g["ClusGroupTypeAvailableStorage"], g["ClusGroupTypeVirtualMachine"],
        g["ClusGroupTypeClusterUpdateAgent"], g["ClusGroupTypeCoreSddc"], g["ClusGroupTypeUserManager"])


def test_cluster_resource_and_csv():
    t = table(RESOURCE_STATE)
    for name, value in [("Unknown", cluster_resource.UNKNOWN), ("Inherited", cluster_resource.INHERITED),
                        ("Initializing", cluster_resource.INITIALIZING), ("Online", cluster_resource.ONLINE),
                        ("Offline", cluster_resource.OFFLINE), ("Failed", cluster_resource.FAILED),
                        ("Pending", cluster_resource.PENDING), ("Online Pending", cluster_resource.ONLINE_PENDING),
                        ("Offline Pending", cluster_resource.OFFLINE_PENDING)]:
        assert value == t[name], name
    c = table(CSV_FAULT_STATE)
    assert (shared_volume.NO_FAULTS, shared_volume.REDIRECTED_ACCESS, shared_volume.NO_ACCESS, shared_volume.IN_MAINTENANCE) == (
        c["No Faults"], c["Redirected Access"], c["No Access"], c["In Maintenance"])


def _ts_constants(name: str) -> dict:
    """The `export const X = n;` of frontend/src/lib/cim-codes/<name>.ts (decimal or 0x)"""
    import re
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "cim-codes" / f"{name}.ts"
    if not path.exists():
        import pytest
        pytest.skip("the frontend is not mounted (check-branch mounts backend/ alone)")
    return {m[1]: int(m[2], 0) for m in re.finditer(r"export const (\w+) = (-?(?:0x[0-9a-fA-F]+|\d+));", path.read_text())}


def test_the_frontend_codes():
    # the pages' tones and checks use the same codes (frontend/src/lib/cim-codes), pinned to the same tables
    h, pd, vd = table(HEALTH), table(PHYSICAL_DISK_STATUS), table(VIRTUAL_DISK_STATUS)
    assert _ts_constants("storage-health") == {"HEALTHY": h["Healthy"], "WARNING": h["Warning"], "UNHEALTHY": h["Unhealthy"],
                                                "UNKNOWN": h["Unknown"]}
    assert _ts_constants("msft-physical-disk") == {"OK": pd["OK"], "IN_MAINTENANCE": pd["In Maintenance Mode"]}
    assert _ts_constants("msft-virtual-disk") == {"OK": vd["OK"]}
    n, g, r = table(NODE_STATE), table(GROUP_STATE), table(RESOURCE_STATE)
    assert _ts_constants("mscluster-node") == {"UNKNOWN": n["Unknown"], "UP": n["Up"], "DOWN": n["Down"], "PAUSED": n["Paused"],
                                               "JOINING": n["Joining"]}
    assert _ts_constants("mscluster-resource-group") == {
        "ONLINE": g["Online"], "OFFLINE": g["Offline"], "FAILED": g["Failed"], "PARTIAL_ONLINE": g["Partial Online"],
        "PENDING": g["Pending"], "AVAILABLE_STORAGE": table(GROUP_TYPE)["ClusGroupTypeAvailableStorage"]}
    assert _ts_constants("mscluster-resource") == {"ONLINE": r["Online"], "OFFLINE": r["Offline"], "FAILED": r["Failed"],
                                                     "PENDING": r["Pending"], "ONLINE_PENDING": r["Online Pending"],
                                                     "OFFLINE_PENDING": r["Offline Pending"]}
    assert _ts_constants("mscluster-shared-volume") == {"NO_FAULTS": table(CSV_FAULT_STATE)["No Faults"]}
