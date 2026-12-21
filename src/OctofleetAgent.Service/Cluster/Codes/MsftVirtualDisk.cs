namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// MSFT_VirtualDisk (root/Microsoft/Windows/Storage).
/// Doc: https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-virtualdisk (HealthStatus, OperationalStatus
/// incl. 0xD002 Detached and 0xD003 Incomplete). Real read (lab, 2026-12-20, a node drained): health 1, OperationalStatus [3]
/// (Warning/Degraded). Pinned by CodeTableChecks; decide by the codes, never by the names.
/// </summary>
public static class MsftVirtualDisk
{
    public static class HealthStatus
    {
        public const int Healthy = 0, Warning = 1, Unhealthy = 2, Unknown = 5;
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        { [0] = "Healthy", [1] = "Warning", [2] = "Unhealthy", [5] = "Unknown" };
    }

    public static class OperationalStatus
    {
        public const int Ok = 2, Degraded = 3, InService = 11, Detached = 0xD002, Incomplete = 0xD003;

        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        {
            [0] = "Unknown", [1] = "Other", [2] = "OK", [3] = "Degraded", [4] = "Stressed", [5] = "Predictive Failure", [6] = "Error",
            [7] = "Non-Recoverable Error", [8] = "Starting", [9] = "Stopping", [10] = "Stopped", [11] = "In Service",
            [12] = "No Contact", [13] = "Lost Communication", [14] = "Aborted", [15] = "Dormant", [16] = "Supporting Entity in Error",
            [17] = "Completed", [18] = "Power Mode", [19] = "Relocating", [0xD002] = "Detached", [0xD003] = "Incomplete",
        };
    }
}
