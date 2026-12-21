"""MSFT_PhysicalDisk (root/Microsoft/Windows/Storage).
Doc: https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-physicaldisk (HealthStatus). The page has no
OperationalStatus table: the values are Windows' own ValueMap of MSFT_PhysicalDisk.OperationalStatus, read on the lab
(a lab node, 2026-12-20) and matched by a real read (a drained node's disks: 53270 = 0xD016 In Maintenance Mode)."""

HEALTHY, WARNING, UNHEALTHY, UNKNOWN = 0, 1, 2, 5

OK = 2
LOST_COMMUNICATION = 13
IN_MAINTENANCE = 0xD016
STARTING_MAINTENANCE = 0xD01C
STOPPING_MAINTENANCE = 0xD01D
# a disk on its way into, in, or on its way out of storage maintenance
MAINTENANCE = (STARTING_MAINTENANCE, IN_MAINTENANCE, STOPPING_MAINTENANCE)
