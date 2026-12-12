using System.Management;
using Microsoft.Win32;

namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// Reads the failover cluster membership (ClusterDetection): the cluster service's start type from the registry, and
/// only when it is enabled the cluster WMI namespace root/MSCluster (MSCluster_Cluster, MSCluster_Node). Read-only and
/// cheap: one registry value on a machine without a cluster. Read when the agent starts, with each system inventory and
/// right before every restart decision (<see cref="Refresh"/>) - no timer of its own.
/// </summary>
public static class ClusterProbe
{
    private static readonly Serilog.ILogger Log = Serilog.Log.ForContext(typeof(ClusterProbe));
    private static readonly object Gate = new();
    private static ClusterMembership? _current;

    /// <summary>The last read (null before the first)</summary>
    public static ClusterMembership? Current { get { lock (Gate) return _current; } }

    /// <summary>Reads the membership now and keeps it; off Windows: not clustered</summary>
    public static ClusterMembership Refresh()
    {
        var membership = OperatingSystem.IsWindows() ? Read() : ClusterMembership.NotClustered;
        ClusterMembership? before;
        lock (Gate)
        {
            before = _current;
            _current = membership;
        }
        if (before == null || before.State != membership.State || before.Name != membership.Name)
        {
            if (membership.State == ClusterState.None)
                Log.Information("Failover cluster: not a cluster node");
            else
                Log.Warning("Failover cluster: {State} (cluster {Name}, S2D {S2D}, nodes {Nodes}{Error}) - Octofleet does not restart this machine",
                    membership.State, membership.Name ?? "-", membership.S2D?.ToString() ?? "unknown", string.Join(", ", membership.Nodes),
                    membership.Error is { } e ? $", {e}" : "");
        }
        return membership;
    }

    private static ClusterMembership Read()
    {
        int? start = null;
        string? registryError = null;
        try
        {
            using var key = Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Services\ClusSvc");
            if (key != null)
                start = key.GetValue("Start") is int value ? value : -1;
        }
        catch (Exception ex) when (ex is System.Security.SecurityException or UnauthorizedAccessException or IOException)
        {
            registryError = ex.Message;
        }
        if (registryError != null || start is null || start == ClusterDetection.StartDisabled)
            return ClusterDetection.Evaluate(start, registryError, null, null);
        try
        {
            // the cluster provider wants packet privacy (Get-WmiObject -Namespace root/MSCluster -Authentication PacketPrivacy)
            var scope = new ManagementScope(@"\\.\root\MSCluster", new ConnectionOptions
            {
                Timeout = Wmi.Timeout,
                Authentication = AuthenticationLevel.PacketPrivacy,
                Impersonation = ImpersonationLevel.Impersonate,
            });
            // SELECT *: S2DEnabled does not exist before Windows Server 2016, a query naming it would fail there
            var clusters = Query(scope, "SELECT * FROM MSCluster_Cluster", "Name", "S2DEnabled");
            var nodes = Query(scope, "SELECT Name FROM MSCluster_Node", "Name");
            return ClusterDetection.Evaluate(start, null, new ClusterDetection.WmiAnswer(clusters, nodes), null);
        }
        catch (Exception ex) when (ex is ManagementException or System.Runtime.InteropServices.COMException
                                       or UnauthorizedAccessException or InvalidOperationException)
        {
            return ClusterDetection.Evaluate(start, null, null, ex.Message);
        }
    }

    private static List<IReadOnlyDictionary<string, object?>> Query(ManagementScope scope, string query, params string[] properties)
    {
        var list = new List<IReadOnlyDictionary<string, object?>>();
        using var searcher = Wmi.Searcher(scope, new ObjectQuery(query));
        foreach (ManagementObject item in searcher.Get())
        {
            using (item)
            {
                var values = new Dictionary<string, object?>(StringComparer.OrdinalIgnoreCase);
                foreach (var name in properties)
                {
                    // a property the class does not have (S2DEnabled on an older server): left out
                    try { values[name] = item[name]; }
                    catch (ManagementException) { }
                }
                list.Add(values);
            }
            if (list.Count >= ClusterDetection.MaxNodes)
                break;
        }
        return list;
    }
}
