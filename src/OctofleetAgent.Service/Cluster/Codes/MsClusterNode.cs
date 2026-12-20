namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// MSCluster_Node (root/MSCluster).
/// Doc: https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-node (State -1..3,
/// NodeDrainStatus 0..3; the same as CLUSTER_NODE_STATE and CLUSTER_NODE_DRAIN_STATUS in clusapi.h). Real read (lab,
/// 2026-12-20): the drained node State 2 / NodeDrainStatus 2, the others 0 / 0. The display names are the documented ones
/// in sentence case. Pinned by CodeTableChecks.
/// </summary>
public static class MsClusterNode
{
    public static class State
    {
        public const int Unknown = -1, Up = 0, Down = 1, Paused = 2, Joining = 3;
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        { [-1] = "Unknown", [0] = "Up", [1] = "Down", [2] = "Paused", [3] = "Joining" };
    }

    public static class NodeDrainStatus
    {
        public const int NotInitiated = 0, InProgress = 1, Completed = 2, Failed = 3;
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        { [0] = "Not initiated", [1] = "In progress", [2] = "Completed", [3] = "Failed" };
    }
}
