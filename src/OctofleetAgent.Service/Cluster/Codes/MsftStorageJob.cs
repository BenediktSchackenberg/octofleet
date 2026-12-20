namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// MSFT_StorageJob (root/Microsoft/Windows/Storage).
/// Doc: https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagejob (JobState 2..12). Real read
/// (lab, 2026-12-20, a node drained): the repairs "LabVol1-Repair" and "ClusterPerformanceHistory-Repair" JobState 5
/// (Suspended). Pinned by CodeTableChecks.
/// </summary>
public static class MsftStorageJob
{
    public static class JobState
    {
        public const int New = 2, Starting = 3, Running = 4, Suspended = 5, ShuttingDown = 6, Completed = 7,
            Terminated = 8, Killed = 9, Exception = 10, Service = 11, QueryPending = 12;

        /// <summary>A job that ended without finishing its work: a repair that failed</summary>
        public static readonly int[] Failed = { Terminated, Killed, Exception };

        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        {
            [2] = "New", [3] = "Starting", [4] = "Running", [5] = "Suspended", [6] = "Shutting Down", [7] = "Completed",
            [8] = "Terminated", [9] = "Killed", [10] = "Exception", [11] = "Service", [12] = "Query Pending",
        };
    }
}
