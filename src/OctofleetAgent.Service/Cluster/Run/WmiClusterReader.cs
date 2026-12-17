using System.Diagnostics;

namespace OctofleetAgent.Service.Cluster.Run;

/// <summary>
/// The pretend run's reader on Windows: the membership (ClusterProbe: one registry value, WMI SELECTs) and the cluster's
/// inventory (ClusterInventoryProbe: WMI SELECTs on root/MSCluster and root/Microsoft/Windows/Storage, each with its own time
/// limit). Both are the read-only code of the cluster inventory; nothing here changes anything. Read regardless of
/// Settings -> Failover clusters' detail switch: the server starts no run while it is Off.
/// </summary>
public sealed class WmiClusterReader : IClusterReader
{
    public ClusterReadResult Read()
    {
        var watch = Stopwatch.StartNew();
        var cpu = Process.GetCurrentProcess().TotalProcessorTime;
        var membership = ClusterProbe.Refresh();
        if (membership.State != ClusterState.Member)
            return Done(null, membership.State == ClusterState.None
                ? "this machine is not a failover cluster node"
                : $"cluster state unknown: {membership.Error}");
        var inventory = ClusterInventoryProbe.Read(membership);
        return inventory == null ? Done(null, "the cluster inventory could not be read") : Done(ClusterSnapshot.From(inventory), null);

        ClusterReadResult Done(ClusterSnapshot? snapshot, string? error) =>
            new(snapshot, Environment.MachineName, error, watch.ElapsedMilliseconds,
                (long)(Process.GetCurrentProcess().TotalProcessorTime - cpu).TotalMilliseconds);
    }
}
