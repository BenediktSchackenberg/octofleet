using System.Diagnostics;

namespace OctofleetAgent.Service.Cluster.Run;

/// <summary>
/// The pretend run's reader on Windows: the membership (ClusterProbe: one registry value, WMI SELECTs) and the cluster's
/// inventory (ClusterInventoryProbe: WMI SELECTs on root/MSCluster and root/Microsoft/Windows/Storage, each with its own time
/// limit) and this node's own values (ReadLocal: memory, VMs, PowerShell lockdown - WMI SELECTs, registry values). Both are the read-only code of the cluster inventory; nothing here changes anything. Read regardless of
/// Settings -> Failover clusters' detail switch: the server starts no run while it is Off.
/// </summary>
public sealed class WmiClusterReader : IClusterReader
{
    public ClusterReadResult Read()
    {
        var watch = Stopwatch.StartNew();
        var cpu = Process.GetCurrentProcess().TotalProcessorTime;
        // each query's rows, time and own thread's CPU (the process's CPU counts every thread of the agent): C5-4
        var queries = QueryCosts.Start();
        try
        {
            return ReadAll(watch, cpu, queries);
        }
        finally
        {
            QueryCosts.Stop();
        }
    }

    private static ClusterReadResult ReadAll(Stopwatch watch, TimeSpan cpu, List<QueryCost> queries)
    {
        var membership = ClusterProbe.Refresh();
        if (membership.State != ClusterState.Member)
            return Done(null, membership.State == ClusterState.None
                ? "this machine is not a failover cluster node"
                : $"cluster state unknown: {membership.Error}");
        var inventory = ClusterInventoryProbe.Read(membership);
        if (inventory == null)
            return Done(null, "the cluster inventory could not be read");
        var clusterQueries = queries.Count;
        var local = ClusterInventoryProbe.ReadLocal();
        // the node's own reads (memory, VMs, policy) are not parts of the inventory: tagged "local" in the costs
        List<QueryCost> costs;
        lock (queries)
            costs = queries.Select((q, i) => i < clusterQueries ? q : q with { Query = "local " + q.Query }).ToList();
        return Done(ClusterSnapshot.From(inventory) with { Local = local }, null) with { Queries = costs, QueryCpuMs = QueryCosts.CpuSum(costs) };

        ClusterReadResult Done(ClusterSnapshot? snapshot, string? error) =>
            new(snapshot, Environment.MachineName, error, watch.ElapsedMilliseconds,
                (long)(Process.GetCurrentProcess().TotalProcessorTime - cpu).TotalMilliseconds,
                (DateTimeOffset.UtcNow - TimeSpan.FromMilliseconds(Environment.TickCount64)).ToString("yyyy-MM-ddTHH:mm:ssZ"));
    }
}
