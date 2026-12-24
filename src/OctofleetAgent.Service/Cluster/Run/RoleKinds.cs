namespace OctofleetAgent.Service.Cluster.Run;

/// <summary>How a kind of clustered role moves when its node is drained, in the run's words. Move: "live" (a running VM:
/// live migration, no outage), "transparent" (Scale-Out File Server: continuously available), "failover" (the role goes
/// offline on one node and online on the other: a short outage), "cluster" (the cluster's own groups). NeedsOk: a
/// confirmed or automatic run refuses until an admin accepts the role (SQL availability groups: the agent cannot read
/// whether the destination replica is synchronized; an unknown type: how it behaves is not known).</summary>
public sealed record RoleKind(string Key, Tx LabelText, string Move, Tx HowText, bool NeedsOk)
{
    public string Label => LabelText.En;
    public string How => HowText.En;
}

/// <summary>The role type table (docs/cluster-runs/plan.md "How roles move"; the server keeps the same table in cluster_run.py
/// ROLE_KINDS): by the group type (MSCluster_ResourceGroup.GroupType) and, for SQL Server, the resource types (registered
/// type names, never translated). Decided by codes and type names only, never by a role's own name.</summary>
public static class RoleKinds
{
    public const string SqlServerResource = "SQL Server";
    public const string SqlAgResource = "SQL Server Availability Group";

    private const string ShortOutage = "failover: offline on this node, online on the other - a short outage";

    private static Tx Outage(Tx what) =>
        Tx.Of("kind.how.outage_with", "failover: offline on this node, online on the other - a short outage ({what})", ("what", what));

    private static readonly Tx Short = Tx.Of("kind.how.outage", "failover: offline on this node, online on the other - a short outage");

    private static readonly Dictionary<int, RoleKind> ByType = new()
    {
        [111] = new("vm", Tx.Of("kind.vm", "VM"), "live", Tx.Of("kind.how.vm", "live migration: the VM keeps running"), false),
        [100] = new("file_server", Tx.Of("kind.file_server", "File Server"), "failover", Tx.Of("kind.how.file_server", "failover: SMB clients reconnect after a short outage (continuously available shares: transparent)"), false),
        [114] = new("sofs", Tx.Of("kind.sofs", "Scale-Out File Server"), "transparent", Tx.Of("kind.how.sofs", "moves transparently: continuously available shares"), false),
        [107] = new("generic_application", Tx.Of("kind.generic_application", "Generic Application"), "failover", Outage(Tx.Of("kind.how.generic_application", "the application restarts")), false),
        [108] = new("generic_service", Tx.Of("kind.generic_service", "Generic Service"), "failover", Outage(Tx.Of("kind.how.generic_service", "the service restarts")), false),
        [109] = new("generic_script", Tx.Of("kind.generic_script", "Generic Script"), "failover", Outage(Tx.Of("kind.how.generic_script", "the script's resource restarts")), false),
        [102] = new("dhcp", Tx.Of("kind.dhcp", "DHCP Server"), "failover", Outage(Tx.Of("kind.how.dhcp", "clients keep their leases")), false),
        [113] = new("iscsi_target", Tx.Of("kind.iscsi_target", "iSCSI Target Server"), "failover", Outage(Tx.Of("kind.how.iscsi_target", "initiators reconnect; with MPIO without errors")), false),
        [103] = new("msdtc", Tx.Of("kind.msdtc", "Distributed Transaction Coordinator"), "failover", Outage(Tx.Of("kind.how.msdtc", "transactions in flight abort")), false),
        [115] = new("replica_broker", Tx.Of("kind.replica_broker", "Hyper-V Replica Broker"), "failover", Outage(Tx.Of("kind.how.replica_broker", "replication waits and catches up")), false),
        [101] = new("print", Tx.Of("kind.print", "Print Server"), "failover", Outage(Tx.Of("kind.how.print", "print jobs in flight may need a restart")), false),
        [104] = new("msmq", Tx.Of("kind.msmq", "Message Queuing"), "failover", Short, false),
        [105] = new("wins", Tx.Of("kind.wins", "WINS Server"), "failover", Short, false),
        [106] = new("dfs_namespace", Tx.Of("kind.dfs_namespace", "DFS Namespace Server"), "failover", Short, false),
        [110] = new("isns", Tx.Of("kind.isns", "iSNS Server"), "failover", Short, false),
        [112] = new("session_broker", Tx.Of("kind.session_broker", "RD Connection Broker"), "failover", Short, false),
        [116] = new("task_scheduler", Tx.Of("kind.task_scheduler", "Clustered Task"), "failover", Short, false),
        [119] = new("storage_replica", Tx.Of("kind.storage_replica", "Storage Replica"), "failover", Outage(Tx.Of("kind.how.storage_replica", "replication resumes")), false),
        [122] = new("infrastructure_fs", Tx.Of("kind.infrastructure_fs", "Infrastructure File Server"), "failover", Short, false),
    };

    public static readonly RoleKind ClusterGroup = new("cluster", Tx.Of("kind.cluster", "cluster group"), "cluster", Tx.Of("kind.how.cluster", "the cluster's own group: moves with the drain"), false);
    public static readonly RoleKind SqlFci = new("sql_fci", Tx.Of("kind.sql_fci", "SQL Server (failover cluster instance)"), "failover", Outage(Tx.Of("kind.how.sql_fci", "SQL Server stops and starts; open transactions roll back")), false);
    public static readonly RoleKind SqlAg = new("sql_ag", Tx.Of("kind.sql_ag", "SQL Server availability group"), "failover", Tx.Of("kind.how.sql_ag", "fails over only to a synchronized synchronous-commit replica - the agent cannot read that state: your OK is needed"), true);

    public static RoleKind Of(ClusterRoleItem role)
    {
        var resources = role.Resources ?? new List<ClusterResourceItem>();
        if (resources.Any(r => string.Equals(r.Type, SqlAgResource, StringComparison.OrdinalIgnoreCase)))
            return SqlAg;
        if (role.IsCore || role.Type is MsClusterResourceGroup.GroupType.CoreSddc or MsClusterResourceGroup.GroupType.UserManager)
            return ClusterGroup;
        if (resources.Any(r => string.Equals(r.Type, SqlServerResource, StringComparison.OrdinalIgnoreCase)))
            return SqlFci;
        if (role.Type is { } type && ByType.TryGetValue(type, out var kind))
            return kind;
        var code = role.Type?.ToString(System.Globalization.CultureInfo.InvariantCulture) ?? "?";
        return new RoleKind("unknown", Tx.Of("kind.unknown", "unknown ({code})", ("code", code)), "failover",
            Tx.Of("kind.how.unknown", "unknown type: expected to fail over with a short outage - your OK is needed"), true);
    }
}
