"""MSFT_VirtualDisk (root/Microsoft/Windows/Storage).
Doc: https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-virtualdisk (HealthStatus, OperationalStatus
incl. 0xD002 Detached, 0xD003 Incomplete)."""

HEALTHY, WARNING, UNHEALTHY, UNKNOWN = 0, 1, 2, 5

OK = 2
DEGRADED = 3
IN_SERVICE = 11
DETACHED = 0xD002
INCOMPLETE = 0xD003
