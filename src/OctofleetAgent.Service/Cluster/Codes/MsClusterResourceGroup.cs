namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// MSCluster_ResourceGroup (root/MSCluster).
/// Docs: https://learn.microsoft.com/en-us/previous-versions/windows/desktop/cluswmi/mscluster-resourcegroup (State -1..4,
/// GroupType 100..115 and 9999), https://learn.microsoft.com/en-us/windows/win32/api/clusapi/ne-clusapi-clusgroup_type
/// (CLUSGROUP_TYPE: 1..5, 100..122, 9999), https://learn.microsoft.com/en-us/previous-versions/windows/desktop/mscs/groups-autofailbacktype
/// (0 prevent, 1 allow). ClusGroupTypeCoreSddc and ClusGroupTypeUserManager are declared after
/// ClusGroupTypeInfrastructureFileServer (122) without a value of their own (123 and 124 by C's enum rule); CoreSddc = 123
/// and UserManager = 124 are matched by real reads (stored inventory, 2026-12-20: "SDDC Group" GroupType 123 on both S2D
/// clusters, "User Manager Group" GroupType 124 on all four). Display names in sentence case. Pinned by CodeTableChecks.
/// </summary>
public static class MsClusterResourceGroup
{
    public static class State
    {
        public const int Unknown = -1, Online = 0, Offline = 1, Failed = 2, PartialOnline = 3, Pending = 4;
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        { [-1] = "Unknown", [0] = "Online", [1] = "Offline", [2] = "Failed", [3] = "Partial online", [4] = "Pending" };
    }

    public static class GroupType
    {
        public const int CoreCluster = 1, AvailableStorage = 2, Temporary = 3, SharedVolume = 4, StoragePool = 5,
            VirtualMachine = 111, ClusterUpdateAgent = 117, CoreSddc = 123, UserManager = 124, Unknown = 9999;

        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        {
            [1] = "Core cluster", [2] = "Available storage", [3] = "Temporary", [4] = "Cluster shared volume", [5] = "Storage pool",
            [100] = "File server", [101] = "Print server", [102] = "DHCP server", [103] = "DTC", [104] = "Message queuing",
            [105] = "WINS server", [106] = "DFS namespace", [107] = "Generic application", [108] = "Generic service",
            [109] = "Generic script", [110] = "iSNS", [111] = "Virtual machine", [112] = "Session broker", [113] = "iSCSI target",
            [114] = "Scale-out file server", [115] = "Hyper-V replica broker", [116] = "Task scheduler",
            [117] = "Cluster-aware updating", [118] = "Scale-out cluster", [119] = "Storage replica",
            [120] = "VM replica coordinator", [121] = "Cross-cluster orchestrator", [122] = "Infrastructure file server",
            [123] = "Core SDDC", [124] = "User manager",
            [9999] = "Unknown",
        };
    }

    public static class AutoFailbackType
    {
        public const int PreventFailback = 0, AllowFailback = 1;
    }
}
