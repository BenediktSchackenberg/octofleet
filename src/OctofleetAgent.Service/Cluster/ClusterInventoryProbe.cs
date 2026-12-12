using System.Diagnostics;
using System.Management;
using Microsoft.Win32;

namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// Reads the failover cluster's inventory (ClusterInventory) - read-only: WMI queries only (SELECT on root/MSCluster and
/// root/Microsoft/Windows/Storage, plus the storage classes' definitions for their status names), one registry value; no
/// PowerShell process, no method call. Runs only on a cluster member, with the system inventory (no timer of its own).
///
/// Every query has its own time limit (<see cref="QueryTimeout"/>): a query that fails or does not answer in time makes its
/// part unknown with the reason; the others are still read. The storage queries run only when S2D is enabled.
/// </summary>
public static class ClusterInventoryProbe
{
    private static readonly Serilog.ILogger Log = Serilog.Log.ForContext(typeof(ClusterInventoryProbe));

    /// <summary>Per query; WMI's own timeout is the same, the outer wait catches a provider that never answers</summary>
    public static readonly TimeSpan QueryTimeout = TimeSpan.FromSeconds(20);
    /// <summary>For all queries together: the system inventory it goes with has a 3 minute limit (InventoryCollector), so
    /// the queries after this are not made and their parts are unknown ("not read: time budget used up")</summary>
    public static readonly TimeSpan Budget = TimeSpan.FromSeconds(90);
    private const int MaxRows = 5000;

    private static readonly object SchemaGate = new();
    private static IReadOnlyDictionary<string, IReadOnlyDictionary<int, string>>? _statusNames;

    public static ClusterInventoryReport? Read(ClusterMembership membership)
    {
        if (!OperatingSystem.IsWindows() || membership.State != ClusterState.Member)
            return null;
        var watch = Stopwatch.StartNew();
        var cpu = Process.GetCurrentProcess().TotalProcessorTime;
        WmiRows Query(ManagementScope scope, string query, params string[] properties) =>
            watch.Elapsed >= Budget
                ? WmiRows.Failed($"not read: the cluster inventory's time budget ({Budget.TotalSeconds:0} s) was used up")
                : QueryOnce(scope, query, Min(QueryTimeout, Budget - watch.Elapsed), properties);
        var cluster = new ManagementScope(@"\\.\root\MSCluster", new ConnectionOptions
        {
            Timeout = QueryTimeout,
            Authentication = AuthenticationLevel.PacketPrivacy,
            Impersonation = ImpersonationLevel.Impersonate,
        });
        // SELECT *: Id, Fqdn and S2DEnabled do not exist on every Windows Server version; a query naming one would fail
        var info = Query(cluster, "SELECT * FROM MSCluster_Cluster", "Name", "Id", "Fqdn", "S2DEnabled");
        var input = new ClusterInventoryInput
        {
            ReadAt = DateTimeOffset.UtcNow,
            Cluster = info,
            RegistryClusterId = info.Ok && info.Rows!.FirstOrDefault()?.GetValueOrDefault("Id") != null ? null : RegistryId(),
            Nodes = Query(cluster, "SELECT * FROM MSCluster_Node", "Name", "Id", "State", "NodeDrainStatus", "NodeDrainTarget"),
            Groups = Query(cluster, "SELECT * FROM MSCluster_ResourceGroup", "Name", "Id", "GroupType", "IsCore", "State", "OwnerNode",
                "AutoFailbackType", "FailbackWindowStart", "FailbackWindowEnd", "Priority", "AntiAffinityClassNames"),
            PreferredOwners = Query(cluster, "SELECT * FROM MSCluster_ResourceGroupToPreferredNode", "GroupComponent", "PartComponent"),
            Resources = Query(cluster, "SELECT * FROM MSCluster_Resource", "Name", "Type", "State", "OwnerNode", "IsClusterSharedVolume"),
            GroupResources = Query(cluster, "SELECT * FROM MSCluster_ResourceGroupToResource", "GroupComponent", "PartComponent"),
            Csvs = Query(cluster, "SELECT * FROM MSCluster_ClusterSharedVolume", "Name", "VolumeName", "FaultState", "BackupState"),
        };
        if (membership.S2D == true)
        {
            var storage = new ManagementScope(@"\\.\root\Microsoft\Windows\Storage", new ConnectionOptions { Timeout = QueryTimeout });
            input = input with
            {
                Pools = Query(storage, "SELECT * FROM MSFT_StoragePool", "ObjectId", "FriendlyName", "IsPrimordial", "HealthStatus",
                    "OperationalStatus", "IsReadOnly", "Size", "AllocatedSize"),
                VirtualDisks = Query(storage, "SELECT * FROM MSFT_VirtualDisk", "ObjectId", "FriendlyName", "HealthStatus",
                    "OperationalStatus", "ResiliencySettingName", "Size", "FootprintOnPool"),
                PhysicalDisks = Query(storage, "SELECT * FROM MSFT_PhysicalDisk", "ObjectId", "UniqueId", "FriendlyName", "SerialNumber",
                    "HealthStatus", "OperationalStatus", "OperationalDetails", "Usage", "MediaType", "CannotPoolReason"),
                StorageNodes = Query(storage, "SELECT * FROM MSFT_StorageNode", "ObjectId", "Name"),
                NodeDisks = Query(storage, "SELECT * FROM MSFT_StorageNodeToPhysicalDisk", "StorageNode", "PhysicalDisk", "IsPhysicallyConnected"),
                Jobs = Query(storage, "SELECT * FROM MSFT_StorageJob", "Name", "JobState", "PercentComplete", "BytesProcessed", "BytesTotal"),
                StatusNames = StatusNames(),
            };
        }
        var report = ClusterInventory.Build(input);
        var cpuMs = (Process.GetCurrentProcess().TotalProcessorTime - cpu).TotalMilliseconds;
        var failed = report.Parts.Where(p => !p.Value.Ok).Select(p => $"{p.Key}: {p.Value.Error}").ToList();
        Log.Information("Failover cluster inventory read in {Ms} ms (agent CPU {Cpu:0} ms): {Parts}{Failed}",
            watch.ElapsedMilliseconds, cpuMs, string.Join(", ", report.Parts.Select(p => $"{p.Key} {p.Value.Ms} ms")),
            failed.Count > 0 ? "; unknown: " + string.Join("; ", failed) : "");
        return report;
    }

    /// <summary>HKLM\Cluster ClusterInstanceID: the cluster's unique Id when MSCluster_Cluster has no Id</summary>
    private static string? RegistryId()
    {
        try
        {
            using var key = Registry.LocalMachine.OpenSubKey("Cluster");
            return key?.GetValue("ClusterInstanceID") as string;
        }
        catch (Exception ex) when (ex is System.Security.SecurityException or UnauthorizedAccessException or IOException)
        {
            return null;
        }
    }

    private static TimeSpan Min(TimeSpan a, TimeSpan b) => a < b ? a : b;

    /// <summary>One query with its time limit; never throws</summary>
    private static WmiRows QueryOnce(ManagementScope scope, string query, TimeSpan limit, string[] properties)
    {
        var watch = Stopwatch.StartNew();
        var task = Task.Run(() => Rows(scope, query, limit, properties));
        try
        {
            // WMI's own timeout applies per object read; this wait bounds the whole query
            if (!task.Wait(limit))
            {
                _ = task.ContinueWith(t => _ = t.Exception, TaskContinuationOptions.OnlyOnFaulted);
                return WmiRows.Failed($"timed out after {limit.TotalSeconds:0} s", watch.ElapsedMilliseconds);
            }
            return new WmiRows(task.Result, null, watch.ElapsedMilliseconds);
        }
        catch (AggregateException ex)
        {
            var inner = ex.InnerException ?? ex;
            var error = inner is ManagementException { ErrorCode: ManagementStatus.Timedout }
                ? $"timed out after {limit.TotalSeconds:0} s" : $"{inner.GetType().Name}: {inner.Message}";
            return WmiRows.Failed(error, watch.ElapsedMilliseconds);
        }
    }

    private static List<IReadOnlyDictionary<string, object?>> Rows(ManagementScope scope, string query, TimeSpan limit, string[] properties)
    {
        var list = new List<IReadOnlyDictionary<string, object?>>();
        using var searcher = new ManagementObjectSearcher(scope, new ObjectQuery(query));
        searcher.Options.ReturnImmediately = true;
        searcher.Options.Timeout = limit;
        foreach (ManagementObject item in searcher.Get())
        {
            using (item)
            {
                var values = new Dictionary<string, object?>(StringComparer.OrdinalIgnoreCase);
                foreach (var name in properties)
                {
                    // a property the class does not have on this Windows version: left out
                    try { values[name] = item[name]; }
                    catch (ManagementException) { }
                }
                list.Add(values);
            }
            if (list.Count >= MaxRows)
                break;
        }
        return list;
    }

    /// <summary>The storage classes' status names from their definitions (ValueMap/Values in English, MS_409), read once per
    /// agent run; it names values Microsoft does not document, such as a disk's "In Maintenance Mode"</summary>
    private static IReadOnlyDictionary<string, IReadOnlyDictionary<int, string>> StatusNames()
    {
        lock (SchemaGate)
        {
            if (_statusNames != null)
                return _statusNames;
            var names = new Dictionary<string, IReadOnlyDictionary<int, string>>();
            var scope = new ManagementScope(@"\\.\root\Microsoft\Windows\Storage", new ConnectionOptions { Timeout = QueryTimeout, Locale = "MS_409" });
            var complete = true;
            foreach (var (cls, property) in new[] { ("MSFT_StoragePool", "OperationalStatus"), ("MSFT_VirtualDisk", "OperationalStatus"),
                                                    ("MSFT_PhysicalDisk", "OperationalStatus"), ("MSFT_StorageJob", "JobState") })
            {
                try
                {
                    var task = Task.Run(() =>
                    {
                        using var definition = new ManagementClass(scope, new ManagementPath(cls), new ObjectGetOptions { UseAmendedQualifiers = true });
                        var qualifiers = definition.Properties[property].Qualifiers;
                        return ClusterInventory.ValueNames(qualifiers["ValueMap"].Value as string[], qualifiers["Values"].Value as string[]);
                    });
                    if (task.Wait(QueryTimeout) && task.Result.Count > 0)
                        names[$"{cls}.{property}"] = task.Result;
                    else
                        complete = false;
                }
                catch (AggregateException ex)
                {
                    complete = false;
                    Log.Debug("Status names of {Class}.{Property} not read (the documented names are used): {Error}",
                        cls, property, ex.InnerException?.Message ?? ex.Message);
                }
            }
            if (complete)
                _statusNames = names;  // read again next time when a definition was not readable
            return names;
        }
    }
}
