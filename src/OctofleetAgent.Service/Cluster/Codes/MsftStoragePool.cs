namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// MSFT_StoragePool (root/Microsoft/Windows/Storage).
/// Doc: https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagepool (HealthStatus, OperationalStatus
/// incl. 0x8000 Majority Disks Unhealthy, 0x8001 Minority Disks Unhealthy; IsReadOnly). Pinned by CodeTableChecks.
/// </summary>
public static class MsftStoragePool
{
    public static class HealthStatus
    {
        public const int Healthy = 0, Warning = 1, Unhealthy = 2, Unknown = 5;
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        { [0] = "Healthy", [1] = "Warning", [2] = "Unhealthy", [5] = "Unknown" };
    }

    public static class OperationalStatus
    {
        public const int Ok = 2;

        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        {
            [0] = "Unknown", [1] = "Other", [2] = "OK", [3] = "Degraded", [4] = "Stressed", [5] = "Predictive Failure", [6] = "Error",
            [7] = "Non-Recoverable Error", [8] = "Starting", [9] = "Stopping", [10] = "Stopped", [11] = "In Service",
            [12] = "No Contact", [13] = "Lost Communication", [14] = "Aborted", [15] = "Dormant", [16] = "Supporting Entity in Error",
            [17] = "Completed", [18] = "Power Mode", [19] = "Relocating",
            [0x8000] = "Majority Disks Unhealthy", [0x8001] = "Minority Disks Unhealthy",
        };
    }
}
