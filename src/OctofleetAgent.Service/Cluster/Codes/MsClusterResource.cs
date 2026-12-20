namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// MSCluster_Resource (root/MSCluster).
/// Doc: https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-resource (State -1, 0..4,
/// 128..130). The resource types the run looks for are the type names Windows reports (real read, lab 2026-12-20: the
/// "SDDC Group" holds "Health" of type "Health Service", "SDDC Management" of type "SDDC Management" and
/// "Cluster Virtual Disk (ClusterPerformanceHistory)" of type "Physical Disk"). Display names in sentence case. Pinned by
/// CodeTableChecks.
/// </summary>
public static class MsClusterResource
{
    public static class State
    {
        public const int Unknown = -1, Inherited = 0, Initializing = 1, Online = 2, Offline = 3, Failed = 4,
            Pending = 128, OnlinePending = 129, OfflinePending = 130;
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        {
            [-1] = "Unknown", [0] = "Inherited", [1] = "Initializing", [2] = "Online", [3] = "Offline", [4] = "Failed",
            [128] = "Pending", [129] = "Online pending", [130] = "Offline pending",
        };
    }

    /// <summary>MSCluster_Resource.Type as Windows reports it (a type name, not a display text: not localized)</summary>
    public static class Type
    {
        public const string HealthService = "Health Service", SddcManagement = "SDDC Management", PhysicalDisk = "Physical Disk";
    }
}
