namespace OctofleetAgent.Service.Cluster.Run;

/// <summary>How a kind of clustered role moves when its node is drained, in the run's words. Move: "live" (a running VM:
/// live migration, no outage), "transparent" (Scale-Out File Server: continuously available), "failover" (the role goes
/// offline on one node and online on the other: a short outage), "cluster" (the cluster's own groups). NeedsOk: a
/// confirmed or automatic run refuses until an admin accepts the role (SQL availability groups: the agent cannot read
/// whether the destination replica is synchronized; an unknown type: how it behaves is not known).</summary>
public sealed record RoleKind(string Key, string Label, string Move, string How, bool NeedsOk);

/// <summary>The role type table (docs/CLUSTER-RUNS.md "Role types"; the server keeps the same table in cluster_run.py
/// ROLE_KINDS): by the group type (MSCluster_ResourceGroup.GroupType) and, for SQL Server, the resource types (registered
/// type names, never translated). Decided by codes and type names only, never by a role's own name.</summary>
public static class RoleKinds
{
    public const string SqlServerResource = "SQL Server";
    public const string SqlAgResource = "SQL Server Availability Group";

    private const string ShortOutage = "failover: offline on this node, online on the other - a short outage";

    private static readonly Dictionary<int, RoleKind> ByType = new()
    {
        [111] = new("vm", "VM", "live", "live migration: the VM keeps running", false),
        [100] = new("file_server", "File Server", "failover",
            "failover: SMB clients reconnect after a short outage (continuously available shares: transparent)", false),
        [114] = new("sofs", "Scale-Out File Server", "transparent", "moves transparently: continuously available shares", false),
        [107] = new("generic_application", "Generic Application", "failover", ShortOutage + " (the application restarts)", false),
        [108] = new("generic_service", "Generic Service", "failover", ShortOutage + " (the service restarts)", false),
        [109] = new("generic_script", "Generic Script", "failover", ShortOutage + " (the script's resource restarts)", false),
        [102] = new("dhcp", "DHCP Server", "failover", ShortOutage + " (clients keep their leases)", false),
        [113] = new("iscsi_target", "iSCSI Target Server", "failover", ShortOutage + " (initiators reconnect; with MPIO without errors)", false),
        [103] = new("msdtc", "Distributed Transaction Coordinator", "failover", ShortOutage + " (transactions in flight abort)", false),
        [115] = new("replica_broker", "Hyper-V Replica Broker", "failover", ShortOutage + " (replication waits and catches up)", false),
        [101] = new("print", "Print Server", "failover", ShortOutage + " (print jobs in flight may need a restart)", false),
        [104] = new("msmq", "Message Queuing", "failover", ShortOutage, false),
        [105] = new("wins", "WINS Server", "failover", ShortOutage, false),
        [106] = new("dfs_namespace", "DFS Namespace Server", "failover", ShortOutage, false),
        [110] = new("isns", "iSNS Server", "failover", ShortOutage, false),
        [112] = new("session_broker", "RD Connection Broker", "failover", ShortOutage, false),
        [116] = new("task_scheduler", "Clustered Task", "failover", ShortOutage, false),
        [119] = new("storage_replica", "Storage Replica", "failover", ShortOutage + " (replication resumes)", false),
        [122] = new("infrastructure_fs", "Infrastructure File Server", "failover", ShortOutage, false),
    };

    public static readonly RoleKind ClusterGroup = new("cluster", "cluster group", "cluster", "the cluster's own group: moves with the drain", false);
    public static readonly RoleKind SqlFci = new("sql_fci", "SQL Server (failover cluster instance)", "failover",
        ShortOutage + " (SQL Server stops and starts; open transactions roll back)", false);
    public static readonly RoleKind SqlAg = new("sql_ag", "SQL Server availability group", "failover",
        "fails over only to a synchronized synchronous-commit replica - the agent cannot read that state: your OK is needed", true);

    public static RoleKind Of(ClusterRoleItem role)
    {
        var resources = role.Resources ?? new List<ClusterResourceItem>();
        if (resources.Any(r => string.Equals(r.Type, SqlAgResource, StringComparison.OrdinalIgnoreCase)))
            return SqlAg;
        if (role.IsCore || role.Type is 123 or 124)
            return ClusterGroup;
        if (resources.Any(r => string.Equals(r.Type, SqlServerResource, StringComparison.OrdinalIgnoreCase)))
            return SqlFci;
        if (role.Type is { } type && ByType.TryGetValue(type, out var kind))
            return kind;
        var code = role.Type?.ToString(System.Globalization.CultureInfo.InvariantCulture) ?? "?";
        return new RoleKind("unknown", $"unknown ({code})", "failover",
            "unknown type: expected to fail over with a short outage - your OK is needed", true);
    }
}
