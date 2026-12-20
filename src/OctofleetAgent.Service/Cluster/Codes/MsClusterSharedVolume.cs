namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// MSCluster_ClusterSharedVolume (root/MSCluster).
/// Doc: https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-clustersharedvolume (FaultState
/// 0, 1, 2, 4; BackupState 0, 1 - the latter also CLUSTER_SHARED_VOLUME_BACKUP_STATE,
/// https://learn.microsoft.com/en-us/windows/win32/api/clusapi/ne-clusapi-cluster_shared_volume_backup_state). Shown only,
/// never decided by. Display names in sentence case. Pinned by CodeTableChecks.
/// </summary>
public static class MsClusterSharedVolume
{
    public static class FaultState
    {
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        { [0] = "No faults", [1] = "Redirected access", [2] = "No access", [4] = "In maintenance" };
    }

    public static class BackupState
    {
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        { [0] = "None", [1] = "In progress" };
    }
}
