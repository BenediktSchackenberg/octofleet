using System.Diagnostics;
using System.Management;
using Microsoft.Win32;

namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// Reads the failover cluster's inventory (ClusterInventory) - read-only: WMI queries only (SELECT on root/MSCluster and
/// root/Microsoft/Windows/Storage, plus the storage classes' definitions for their status names), one registry value; no
/// PowerShell process; one method call, with S2D: MSFT_StorageSubSystem.Diagnose (Q1, the Health Service's faults - a read,
/// ReadOnlyCalls.cs). (ReadLocal, a run's own read of this node, adds one read-only PowerShell: Q5.) Runs only on a cluster member, with the system inventory (no timer of its own).
///
/// Every query has its own time limit (<see cref="QueryTimeout"/>): a query that fails or does not answer in time makes its
/// part unknown with the reason; the others are still read. The storage queries run only when S2D is enabled.
/// </summary>
public static class ClusterInventoryProbe
{
    private static readonly Serilog.ILogger Log = Serilog.Log.ForContext(typeof(ClusterInventoryProbe));

    /// <summary>Per query; WMI's own timeout is the same, the outer wait catches a provider that never answers</summary>
    public static readonly TimeSpan QueryTimeout = TimeSpan.FromSeconds(20);

    /// <summary>Q5: the PowerShell that reads the language mode and the AppLocker policy (the node's own values, a run's read)</summary>
    public static readonly TimeSpan PolicyReadTimeout = TimeSpan.FromSeconds(30);
    /// <summary>For all queries together: the system inventory it goes with has a 3 minute limit (InventoryCollector), so
    /// the queries after this are not made and their parts are unknown ("not read: time budget used up")</summary>
    public static readonly TimeSpan Budget = TimeSpan.FromSeconds(90);
    private const int MaxRows = 5000;
    /// <summary>For an association: every reference property, whatever its name</summary>
    private const string Refs = "*refs";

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
                ? WmiRows.Failed($"not read: the cluster inventory's time budget ({CpuTime.Seconds(Budget)}) was used up after {CpuTime.Seconds(watch.Elapsed)}")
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
            // PrivateProperties: an IP address resource's Address/SubnetMask/PrefixLength/EnableDhcp, a network name's DnsName -
            // the cluster's and the roles' client access points from this one query, never one per role
            Resources = Query(cluster, "SELECT * FROM MSCluster_Resource", "Name", "Type", "State", "OwnerNode", "IsClusterSharedVolume",
                "PrivateProperties"),
            GroupResources = Query(cluster, "SELECT * FROM MSCluster_ResourceGroupToResource", "GroupComponent", "PartComponent"),
            // the nodes each resource may run on: a role goes back to a node only when all its resources may run there
            PossibleOwners = Query(cluster, "SELECT * FROM MSCluster_ResourceToPossibleOwner", "GroupComponent", "PartComponent"),
            Csvs = Query(cluster, "SELECT * FROM MSCluster_ClusterSharedVolume", "__RELPATH", "Name", "VolumeName", "FaultState", "BackupState"),
            // the CSV's resource (its owner node and state): the CSV's Name is its path, not the resource's name
            CsvResources = Query(cluster, "SELECT * FROM MSCluster_ClusterSharedVolumeToResource", Refs),
            // a role's disk resources' size: three cluster-wide queries, never one per role
            ResourceDisks = Query(cluster, "SELECT * FROM MSCluster_ResourceToDisk", Refs),
            DiskPartitionLinks = Query(cluster, "SELECT * FROM MSCluster_DiskToDiskPartition", Refs),
            DiskPartitions = Query(cluster, "SELECT * FROM MSCluster_DiskPartition", "__RELPATH", "Path", "TotalSize"),
        };
        var storage = new ManagementScope(@"\\.\root\Microsoft\Windows\Storage", new ConnectionOptions { Timeout = QueryTimeout });
        // the model of the disks behind the roles' disk resources (a shared VHDX is "Msft Virtual Disk"): two cluster-wide
        // queries, only when a role has a disk
        if (input.ResourceDisks.Ok && input.ResourceDisks.Rows!.Count > 0)
            input = input with
            {
                ClusterDisks = Query(cluster, "SELECT * FROM MSCluster_Disk", "__RELPATH", "Id", "UniqueId", "GptGuid", "Signature"),
                LocalDisks = Query(storage, "SELECT * FROM MSFT_Disk", "UniqueId", "Guid", "Signature", "FriendlyName", "Manufacturer", "Model"),
            };
        if (membership.S2D == true)
        {
            input = input with
            {
                Pools = Query(storage, "SELECT * FROM MSFT_StoragePool", "ObjectId", "FriendlyName", "IsPrimordial", "HealthStatus",
                    "OperationalStatus", "IsReadOnly", "Size", "AllocatedSize"),
                VirtualDisks = Query(storage, "SELECT * FROM MSFT_VirtualDisk", "ObjectId", "FriendlyName", "HealthStatus",
                    "OperationalStatus", "ResiliencySettingName", "Size", "FootprintOnPool"),
                PhysicalDisks = Query(storage, "SELECT * FROM MSFT_PhysicalDisk", "__RELPATH", "ObjectId", "UniqueId", "FriendlyName",
                    "SerialNumber", "HealthStatus", "OperationalStatus", "OperationalDetails", "Usage", "MediaType", "BusType", "Size",
                    "EnclosureNumber", "SlotNumber", "CannotPoolReason"),
                StorageNodes = Query(storage, "SELECT * FROM MSFT_StorageNode", "__RELPATH", "ObjectId", "Name"),
                NodeDisks = Query(storage, "SELECT * FROM MSFT_StorageNodeToPhysicalDisk", Refs, "IsPhysicallyConnected"),
                Jobs = Query(storage, "SELECT * FROM MSFT_StorageJob", "Name", "JobState", "PercentComplete", "BytesProcessed", "BytesTotal"),
                // Q1: the Health Service's current faults (a read: MSFT_StorageSubSystem.Diagnose, ReadOnlyCalls)
                HealthFaults = ReadOnlyCalls.HealthFaults(QueryTimeout),
                StatusNames = StatusNames(),
            };
            // The class enumeration may give no usable disk-node links (seen on a 3-node S2D cluster: every disk without a
            // node). Then the links are read per storage node (REFERENCES OF the node: one query per node, at most 16)
            if (ClusterInventory.MatchDiskNodes(input.PhysicalDisks!, input.StorageNodes!, input.NodeDisks!) is { } m && m.Matched < m.Disks)
            {
                var rows = new List<IReadOnlyDictionary<string, object?>>();
                long ms = 0;
                string? error = null;
                foreach (var node in input.StorageNodes!.Rows!.Take(ClusterDetection.MaxNodes))
                {
                    if (node.GetValueOrDefault("__RELPATH") is not string path)
                        continue;
                    var q = Query(storage, $"REFERENCES OF {{{path}}} WHERE ResultClass = MSFT_StorageNodeToPhysicalDisk", Refs, "IsPhysicallyConnected");
                    ms += q.Ms;
                    if (!q.Ok) { error = q.Error; break; }
                    rows.AddRange(q.Rows!);
                }
                var perNode = new WmiRows(rows, null, input.NodeDisks!.Ms + ms);
                if (error == null && ClusterInventory.MatchDiskNodes(input.PhysicalDisks!, input.StorageNodes!, perNode).Matched > m.Matched)
                    input = input with { NodeDisks = perNode, NodeDisksSource = "per storage node" };
                else
                    input = input with
                    {
                        NodeDisks = input.NodeDisks with { Ms = input.NodeDisks.Ms + ms },
                        NodeDisksSource = error != null ? $"per storage node: {error}" : $"per storage node: {rows.Count} links, no better",
                    };
            }
        }
        var report = ClusterInventory.Build(input);
        var cpuMs = (Process.GetCurrentProcess().TotalProcessorTime - cpu).TotalMilliseconds;
        var failed = report.Parts.Where(p => !p.Value.Ok).Select(p => $"{p.Key}: {p.Value.Error}").ToList();
        Log.Information("Failover cluster inventory read in {Ms} ms (agent CPU {Cpu}): {Parts}{Failed}",
            watch.ElapsedMilliseconds, CpuTime.Text(cpuMs), string.Join(", ", report.Parts.Select(p => $"{p.Key} {p.Value.Ms} ms")),
            failed.Count > 0 ? "; unknown: " + string.Join("; ", failed) : "");
        return report;
    }

    /// <summary>What only this node can tell (NodeLocal): its memory, its Hyper-V VMs with their memory, the PowerShell
    /// lockdown values - WMI SELECTs, registry values and one read-only PowerShell (the language mode and AppLocker policy,
    /// Q5), each with its time limit; never throws</summary>
    public static NodeLocalReport? ReadLocal()
    {
        if (!OperatingSystem.IsWindows())
            return null;
        var cimv2 = new ManagementScope(@"\\.\root\cimv2", new ConnectionOptions { Timeout = QueryTimeout });
        var input = new NodeLocalInput
        {
            ReadAt = DateTimeOffset.UtcNow,
            Os = QueryOnce(cimv2, "SELECT TotalVisibleMemorySize, FreePhysicalMemory FROM Win32_OperatingSystem", QueryTimeout,
                new[] { "TotalVisibleMemorySize", "FreePhysicalMemory" }),
        };
        var virtualization = new ManagementScope(@"\\.\root\virtualization\v2", new ConnectionOptions { Timeout = QueryTimeout });
        // Hyper-V installed: its management service exists (a registry key); no Hyper-V = no Msvm query (NodeLocal.WithHyperV)
        var hyperV = NodeLocal.HyperVInstalled(() =>
        {
            using var vmms = Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Services\vmms");
            return vmms != null;
        });
        input = NodeLocal.WithHyperV(input, hyperV, (scope, wql, properties) =>
            QueryOnce(scope == NodeLocal.VirtualizationScope ? virtualization : cimv2, wql, QueryTimeout, properties));
        // SELECT *: AdministrativeAccessPoint does not exist before Windows Server 2012 R2 (a query naming it would fail)
        var cluster = QueryOnce(new ManagementScope(@"\\.\root\MSCluster", new ConnectionOptions
            {
                Timeout = QueryTimeout, Authentication = AuthenticationLevel.PacketPrivacy, Impersonation = ImpersonationLevel.Impersonate,
            }), "SELECT * FROM MSCluster_Cluster", QueryTimeout, new[] { "AdministrativeAccessPoint" });
        if (cluster.Ok && cluster.Rows!.FirstOrDefault()?.GetValueOrDefault("AdministrativeAccessPoint") is IConvertible aap)
        {
            try { input = input with { AccessPoint = aap.ToInt32(System.Globalization.CultureInfo.InvariantCulture) }; }
            catch (Exception ex) when (ex is FormatException or InvalidCastException or OverflowException) { }
        }
        try
        {
            input = input with { Registry = ReadRegistry() };
        }
        catch (Exception ex) when (ex is System.Security.SecurityException or UnauthorizedAccessException or IOException
                                   or FormatException or InvalidCastException or OverflowException)
        {
            input = input with { RegistryError = $"{ex.GetType().Name}: {ex.Message}" };
        }
        input = ReadWuaSetting(input);
        // Q5 (round 10): documented values only - the language mode the run's PowerShell gets and AppLocker's effective
        // policy as XML, read by one PowerShell started like the run's commands (NodeLocal.PolicyReadScript, read-only);
        // WDAC from Win32_DeviceGuard. No __PSLockdownPolicy, no SrpV2 registry number (neither is documented).
        var guard = QueryOnce(new ManagementScope(@"\\.\root\Microsoft\Windows\DeviceGuard", new ConnectionOptions { Timeout = QueryTimeout }),
            "SELECT UsermodeCodeIntegrityPolicyEnforcementStatus FROM Win32_DeviceGuard", QueryTimeout,
            new[] { "UsermodeCodeIntegrityPolicyEnforcementStatus" });
        var guardValue = guard.Ok ? guard.Rows!.FirstOrDefault()?.GetValueOrDefault("UsermodeCodeIntegrityPolicyEnforcementStatus") : null;
        try
        {
            // Device Guard not available on this edition: no WDAC enforcement to report
            input = input with { UserModeCodeIntegrity = guardValue == null ? null : Convert.ToInt32(guardValue, System.Globalization.CultureInfo.InvariantCulture) };
        }
        catch (Exception ex) when (ex is FormatException or InvalidCastException or OverflowException) { }
        try
        {
            var run = ReadOnlyCalls.PowerShellPolicy(PolicyReadTimeout);
            var (mode, xml, error) = run == null ? (null, null, "PowerShell did not start") : NodeLocal.ParsePolicyRead(run.Stdout, run.Stderr, run.ExitCode);
            input = input with { PolicyRead = mode != null && xml != null, LanguageMode = mode, AppLockerXml = xml, PolicyError = error };
        }
        catch (Exception ex) when (ex is TimeoutException or System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            input = input with { PolicyRead = false, PolicyError = $"{ex.GetType().Name}: {ex.Message}" };
        }
        return NodeLocal.Build(input);
    }

    /// <summary>Q4: Windows Update's own setting, read only (IAutomaticUpdatesSettings.NotificationLevel - a property read,
    /// nothing is changed or saved), measured like a query (local WUA AutoUpdate.Settings)</summary>
    private static NodeLocalInput ReadWuaSetting(NodeLocalInput input)
    {
        var watch = Stopwatch.StartNew();
        var start = ThreadCpu.CurrentMs();
        int? level = null;
        string? error = null;
        try
        {
            var type = Type.GetTypeFromProgID("Microsoft.Update.AutoUpdate");
            if (type == null)
                error = "Microsoft.Update.AutoUpdate not available";
            else
            {
                dynamic? au = Activator.CreateInstance(type);
                level = au == null ? null : (int)au.Settings.NotificationLevel;
                if (au == null)
                    error = "Microsoft.Update.AutoUpdate could not be created";
            }
        }
        catch (Exception ex) when (ex is System.Runtime.InteropServices.COMException or InvalidCastException or UnauthorizedAccessException
                                   or Microsoft.CSharp.RuntimeBinder.RuntimeBinderException or TypeLoadException)
        {
            error = $"{ex.GetType().Name}: {ex.Message}";
        }
        var end = ThreadCpu.CurrentMs();
        QueryCosts.Add(new QueryCost("local WUA AutoUpdate.Settings", level == null ? 0 : 1, watch.ElapsedMilliseconds,
            start is { } a && end is { } b ? Math.Max(0, b - a) : null, error));
        return input with { WuaNotificationLevel = level, WuaError = error };
    }

    /// <summary>The registry values of NodeLocal: build, a pending restart, Windows Update's source and policy, Exchange
    /// (values only - nothing is written)</summary>
    internal static NodeRegistry ReadRegistry()
    {
        var hklm = Registry.LocalMachine;
        static int? Dword(RegistryKey? key, string name) => key?.GetValue(name) is int i ? i : null;
        using var version = hklm.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion");
        using var wuReboot = hklm.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired");
        using var cbs = hklm.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending");
        using var session = hklm.OpenSubKey(@"SYSTEM\CurrentControlSet\Control\Session Manager");
        using var wu = hklm.OpenSubKey(@"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate");
        using var au = hklm.OpenSubKey(@"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU");
        using var ex15 = hklm.OpenSubKey(@"SOFTWARE\Microsoft\ExchangeServer\v15\Setup");
        using var ex14 = hklm.OpenSubKey(@"SOFTWARE\Microsoft\ExchangeServer\v14\Setup");
        return new NodeRegistry
        {
            CurrentBuildNumber = version?.GetValue("CurrentBuildNumber") as string,
            Ubr = Dword(version, "UBR"),
            WuRebootRequired = wuReboot != null,
            CbsRebootPending = cbs != null,
            PendingRollups = PendingRestartReader.Rollups(out _),
            PendingFileRename = session?.GetValue("PendingFileRenameOperations") is string[] { Length: > 0 },
            WuServer = wu?.GetValue("WUServer") as string,
            UseWuServer = Dword(au, "UseWUServer"),
            NoAutoUpdate = Dword(au, "NoAutoUpdate"),
            AuOptions = Dword(au, "AUOptions"),
            ScheduledInstallDay = Dword(au, "ScheduledInstallDay"),
            ScheduledInstallTime = Dword(au, "ScheduledInstallTime"),
            NoAutoRebootWithLoggedOnUsers = Dword(au, "NoAutoRebootWithLoggedOnUsers"),
            AlwaysAutoRebootAtScheduledTime = Dword(au, "AlwaysAutoRebootAtScheduledTime"),
            Exchange = ex15 != null || ex14 != null,
        };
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

    /// <summary>While a node is drained: the roles still on it and the resources Windows is moving there right now. Two SELECTs,
    /// filtered by the provider; null when one was not read</summary>
    public static Steps.DrainState? ReadDrain(string node)
    {
        if (!OperatingSystem.IsWindows() || !Logs.ClusterLogCommands.SafeName(node))
            return null;
        var cluster = new ManagementScope(@"\\.\root\MSCluster", new ConnectionOptions
        {
            Timeout = DrainQueryTimeout, Authentication = AuthenticationLevel.PacketPrivacy, Impersonation = ImpersonationLevel.Impersonate,
        });
        var roles = QueryOnce(cluster, $"SELECT * FROM MSCluster_ResourceGroup WHERE OwnerNode = '{node}'", DrainQueryTimeout,
            new[] { "Name", "GroupType" });
        var pending = QueryOnce(cluster, $"SELECT * FROM MSCluster_Resource WHERE OwnerNode = '{node}' AND State >= {MsClusterResource.State.Pending}",
            DrainQueryTimeout, new[] { "Name", "Type", "OwnerGroup", "State" });
        if (roles.Rows == null || pending.Rows == null)
            return null;
        static string? Text(IReadOnlyDictionary<string, object?> row, string name) => row.TryGetValue(name, out var v) ? v?.ToString() : null;
        static int Int(IReadOnlyDictionary<string, object?> row, string name) =>
            row.TryGetValue(name, out var v) && v != null ? Convert.ToInt32(v, System.Globalization.CultureInfo.InvariantCulture) : 0;
        return new Steps.DrainState(
            roles.Rows.Select(r => new Steps.DrainRole(Text(r, "Name") ?? "-", Int(r, "GroupType"))).OrderBy(r => r.Name, StringComparer.Ordinal).ToList(),
            pending.Rows.Select(r => new Steps.DrainResource(Text(r, "Name") ?? "-", Text(r, "Type"), Text(r, "OwnerGroup"), Int(r, "State")))
                .OrderBy(r => r.Name, StringComparer.Ordinal).ToList());
    }

    private static readonly TimeSpan DrainQueryTimeout = TimeSpan.FromSeconds(8);

    private static TimeSpan Min(TimeSpan a, TimeSpan b) => a < b ? a : b;

    /// <summary>One query with its time limit; never throws</summary>
    private static WmiRows QueryOnce(ManagementScope scope, string query, TimeSpan limit, string[] properties)
    {
        var watch = Stopwatch.StartNew();
        // the CPU time of the thread that runs the query (the process's counts every thread of the agent): QueryCosts
        double? cpu = null;
        var task = Task.Run(() =>
        {
            var start = ThreadCpu.CurrentMs();
            try
            {
                return Rows(scope, query, limit, properties);
            }
            finally
            {
                var end = ThreadCpu.CurrentMs();
                cpu = start is { } a && end is { } b ? Math.Max(0, b - a) : null;
            }
        });
        WmiRows result;
        try
        {
            // WMI's own timeout applies per object read; this wait bounds the whole query
            if (!task.Wait(limit))
            {
                _ = task.ContinueWith(t => _ = t.Exception, TaskContinuationOptions.OnlyOnFaulted);
                result = WmiRows.Failed($"timed out after {CpuTime.Seconds(watch.Elapsed)} (time limit {CpuTime.Seconds(limit)})", watch.ElapsedMilliseconds);
            }
            else
                result = new WmiRows(task.Result, null, watch.ElapsedMilliseconds);
        }
        catch (AggregateException ex)
        {
            var inner = ex.InnerException ?? ex;
            var error = inner is ManagementException { ErrorCode: ManagementStatus.Timedout }
                ? $"timed out after {CpuTime.Seconds(watch.Elapsed)} (time limit {CpuTime.Seconds(limit)})" : $"{inner.GetType().Name}: {inner.Message}";
            result = WmiRows.Failed(error, watch.ElapsedMilliseconds);
        }
        // a query still running (timed out) has no CPU time yet: not measured
        QueryCosts.Add(new QueryCost(QueryCosts.Name(query), result.Rows?.Count ?? 0, result.Ms, task.IsCompleted ? cpu : null, result.Error));
        return result;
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
                    if (name == Refs)
                    {
                        foreach (var p in item.Properties)
                            if (p.Type == CimType.Reference)
                                values[p.Name] = p.Value;
                        continue;
                    }
                    if (name == "__RELPATH")
                    {
                        // the object's own path, to match the references of associations to it
                        values[name] = item.Path?.RelativePath;
                        continue;
                    }
                    // a property the class does not have on this Windows version: left out
                    try { var v = item[name]; values[name] = v is ManagementBaseObject embedded ? Embedded(embedded) : v; }
                    catch (ManagementException) { }
                }
                list.Add(values);
            }
            if (list.Count >= MaxRows)
                break;
        }
        return list;
    }

    /// <summary>The private properties read from an embedded object (MSCluster_Resource.PrivateProperties): only these, a
    /// resource type's other private properties (a VM's configuration, ...) are not kept</summary>
    private static readonly string[] PrivateNames = { "Address", "SubnetMask", "PrefixLength", "EnableDhcp", "DnsName", "Name" };

    private static IReadOnlyDictionary<string, object?> Embedded(ManagementBaseObject embedded)
    {
        using (embedded)
        {
            var values = new Dictionary<string, object?>(StringComparer.OrdinalIgnoreCase);
            foreach (var p in embedded.Properties)
                if (Array.IndexOf(PrivateNames, p.Name) >= 0)
                    values[p.Name] = p.Value;
            return values;
        }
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
                                                    ("MSFT_PhysicalDisk", "OperationalStatus"), ("MSFT_PhysicalDisk", "Usage"),
                                                    ("MSFT_PhysicalDisk", "MediaType"), ("MSFT_PhysicalDisk", "BusType"),
                                                    ("MSFT_StorageJob", "JobState") })
            {
                try
                {
                    var task = Task.Run(() =>
                    {
                        using var definition = new ManagementClass(scope, new ManagementPath(cls), new ObjectGetOptions { UseAmendedQualifiers = true });
                        try
                        {
                            var qualifiers = definition.Properties[property].Qualifiers;
                            return ClusterInventory.ValueNames(qualifiers["ValueMap"].Value as string[], qualifiers["Values"].Value as string[]);
                        }
                        catch (ManagementException ex) when (ex.ErrorCode == ManagementStatus.NotFound)
                        {
                            // a property or qualifier this Windows version does not have: the documented names, not read again
                            return new Dictionary<int, string>();
                        }
                    });
                    if (!task.Wait(QueryTimeout))
                        complete = false;
                    else if (task.Result.Count > 0)
                        names[$"{cls}.{property}"] = task.Result;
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
