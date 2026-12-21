"""MSFT_StoragePool (root/Microsoft/Windows/Storage).
Doc: https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagepool (HealthStatus)."""

HEALTHY, WARNING, UNHEALTHY, UNKNOWN = 0, 1, 2, 5
# the worst first, for the one health the cluster list shows
SEVERITY = {HEALTHY: 0, WARNING: 1, UNKNOWN: 2, UNHEALTHY: 3}
