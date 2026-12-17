using System.Globalization;
using System.Text.Json.Serialization;

namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// The failover cluster's inventory as one node sees it (step 1 of cluster-aware updates: detect and show, read-only).
/// Sent with the system inventory as `cluster.inventory`. Every part (nodes, roles, CSVs and the S2D storage parts) is read
/// on its own with a time limit: a part that failed or timed out is sent with ok = false and the reason - never as healthy.
///
/// Pure: built from the WMI answers (<see cref="ClusterInventoryInput"/>) and tested off Windows
/// (OctofleetAgent.Cluster.Tests); ClusterInventoryProbe does the reading.
/// </summary>
public sealed class ClusterInventoryReport
{
    /// <summary>The cluster's unique Id (MSCluster_Cluster.Id, else HKLM\Cluster ClusterInstanceID); null: not readable -
    /// the server then keys the cluster by its name</summary>
    public string? Id { get; set; }
    /// <summary>wmi, registry or null</summary>
    public string? IdSource { get; set; }
    public string? Name { get; set; }
    public string? Fqdn { get; set; }
    public bool? S2d { get; set; }
    /// <summary>When this node read it (UTC, ISO 8601)</summary>
    public string ReadAt { get; set; } = "";
    /// <summary>nodes, roles, csvs; with S2D also pools, virtualDisks, disks, jobs</summary>
    public Dictionary<string, ClusterInventoryPart> Parts { get; set; } = new();
}

/// <summary>One part: what was read (items), or why not (ok false, error); ms the query time</summary>
public sealed class ClusterInventoryPart
{
    public bool Ok { get; set; }
    public string? Error { get; set; }
    public long Ms { get; set; }
    /// <summary>A side query of the part that failed (e.g. preferred owners): the part is read, that field is unknown</summary>
    public List<string>? Notes { get; set; }
    public object? Items { get; set; }
}

public sealed record ClusterNodeItem(string Name, string? Id, int? State, string StateName, int? Drain, string? DrainName, string? DrainTarget);

/// <summary>A role's resource; Size: a disk resource's partitions in bytes (MSCluster_ResourceToDisk ->
/// MSCluster_DiskToDiskPartition -> MSCluster_DiskPartition.TotalSize), null when not a disk or not readable</summary>
public sealed record ClusterResourceItem(string Name, string? Type, int? State, string StateName, long? Size = null)
{
    // only for the types they belong to: left out of the JSON otherwise (a cluster has hundreds of resources)
    /// <summary>IP Address / IPv6 Address resource (private properties): the address, its prefix length (IPv6 PrefixLength,
    /// IPv4 from SubnetMask), the IPv4 SubnetMask, EnableDhcp, and whether it is IPv6</summary>
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] public string? Address { get; init; }
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] public int? PrefixLength { get; init; }
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] public string? SubnetMask { get; init; }
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] public bool? Dhcp { get; init; }
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] public bool? Ipv6 { get; init; }
    /// <summary>Network Name resource: its DNS name (private property DnsName, else Name)</summary>
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] public string? DnsName { get; init; }
    /// <summary>Physical Disk resource: the model of the disk behind it (MSFT_Disk FriendlyName, else Manufacturer Model) and
    /// whether that is a Hyper-V virtual disk ("Msft Virtual Disk": inside a guest cluster, a shared VHDX)</summary>
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] public string? Model { get; init; }
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] public bool? VirtualDisk { get; init; }
    /// <summary>The nodes this resource may run on (MSCluster_ResourceToPossibleOwner); null: not read</summary>
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] public List<string>? PossibleOwners { get; init; }
}

public sealed record ClusterRoleItem(
    string Name, string? Id, int? Type, string TypeName, bool IsCore, int? State, string StateName, string? OwnerNode,
    /// <summary>In the order the cluster returned them; null: not readable</summary>
    List<string>? PreferredOwners,
    /// <summary>true allow failback, false prevent; null unknown</summary>
    bool? AutoFailback, int? FailbackWindowStart, int? FailbackWindowEnd, int? Priority, List<string> AntiAffinityClassNames,
    /// <summary>null: not readable</summary>
    List<ClusterResourceItem>? Resources);

/// <summary>A CSV; owner node and state are those of its cluster resource (Resource, e.g. "Cluster Virtual Disk (Volume1)"),
/// found by MSCluster_ClusterSharedVolumeToResource - the CSV's Name is its path, not the resource's name</summary>
public sealed record ClusterCsvItem(string Name, string? VolumeName, int? FaultState, string FaultStateName, int? BackupState,
    string? OwnerNode, int? State, string StateName, string? Resource = null);

public sealed record StoragePoolItem(string Name, int? Health, string HealthName, List<string> OperationalStatus, bool? ReadOnly,
    long? Size, long? Allocated);

public sealed record VirtualDiskItem(string Name, int? Health, string HealthName, List<string> OperationalStatus, string? Resiliency,
    long? Size, long? Footprint, List<int>? StatusCodes = null)
{
    /// <summary>Healthy and only OK - decided by the codes (HealthStatus 0, OperationalStatus 2), never by the names, which
    /// a machine may give in its own language; names only for reports without codes (older agents' fakes)</summary>
    public bool Ok => Health == 0 && (StatusCodes != null
        ? StatusCodes.Count == 1 && StatusCodes[0] == StatusCode.Ok
        : OperationalStatus.Count == 1 && OperationalStatus[0] == "OK");
}

/// <summary>The OperationalStatus codes the run decides by (MSFT_PhysicalDisk / MSFT_VirtualDisk ValueMap)</summary>
public static class StatusCode
{
    public const int Ok = 2, LostCommunication = 13, Detached = 0xD002, Incomplete = 0xD003,
        StartingMaintenance = 0xD011, InMaintenance = 0xD012, StoppingMaintenance = 0xD013;
}

public sealed record PhysicalDiskItem(string Name, string? Serial, int? Health, string HealthName, List<string> OperationalStatus,
    string? Usage, string? MediaType, bool Maintenance, string? Bus = null, long? Size = null, int? Enclosure = null, int? Slot = null,
    List<int>? StatusCodes = null, bool InMaintenance = false)
{
    /// <summary>Healthy and only OK: what a disk should be; every other disk is listed first. By the codes (HealthStatus 0,
    /// OperationalStatus 2), names only without codes</summary>
    public bool Ok => Health == 0 && !Maintenance && (StatusCodes != null
        ? StatusCodes.Count == 1 && StatusCodes[0] == StatusCode.Ok
        : OperationalStatus.Count == 1 && OperationalStatus[0] == "OK");
}

/// <summary>The pool's disks of one storage node (Name null: disks no node could be told for): the counts and every disk,
/// those not Healthy and OK (or in maintenance) first. S2D has at most 416 disks per pool, so the list stays small.
/// Maintenance: disks starting, in or stopping maintenance (decides "none in maintenance"); InMaintenance: disks fully In
/// Maintenance Mode (decides "all in maintenance") - so a disk on its way in or out never counts for either wrongly.</summary>
public sealed record StorageNodeDisks(string? Name, int Total, int Healthy, int Warning, int Unhealthy, int UnknownHealth,
    int Maintenance, List<PhysicalDiskItem> Disks, int? InMaintenanceCount = null)
{
    /// <summary>Disks fully In Maintenance Mode (fakes without the count: Maintenance)</summary>
    public int InMaintenance => InMaintenanceCount ?? Maintenance;
}

public sealed record StorageJobItem(string Name, int? State, string StateName, bool Running, int? Percent, long? BytesProcessed, long? BytesTotal);

/// <summary>One WMI query's answer: the objects (property name -> value), or the error (failed or timed out)</summary>
public sealed record WmiRows(IReadOnlyList<IReadOnlyDictionary<string, object?>>? Rows, string? Error, long Ms)
{
    public static WmiRows Of(params IReadOnlyDictionary<string, object?>[] rows) => new(rows, null, 0);
    public static WmiRows Failed(string error, long ms = 0) => new(null, error, ms);
    public bool Ok => Rows != null && Error == null;
}

/// <summary>What ClusterInventoryProbe read; a null query was not made (storage without S2D)</summary>
public sealed record ClusterInventoryInput
{
    public WmiRows Cluster { get; init; } = WmiRows.Failed("not read");
    public string? RegistryClusterId { get; init; }
    public WmiRows Nodes { get; init; } = WmiRows.Failed("not read");
    public WmiRows Groups { get; init; } = WmiRows.Failed("not read");
    public WmiRows PreferredOwners { get; init; } = WmiRows.Failed("not read");
    public WmiRows Resources { get; init; } = WmiRows.Failed("not read");
    public WmiRows GroupResources { get; init; } = WmiRows.Failed("not read");
    /// <summary>MSCluster_ResourceToPossibleOwner (resource -> node); optional - without it a role's possible owners are unknown</summary>
    public WmiRows PossibleOwners { get; init; } = WmiRows.Failed("not read");
    public WmiRows Csvs { get; init; } = WmiRows.Failed("not read");
    /// <summary>MSCluster_ClusterSharedVolumeToResource: the CSV's resource (references)</summary>
    public WmiRows CsvResources { get; init; } = WmiRows.Failed("not read");
    /// <summary>MSCluster_ResourceToDisk, MSCluster_DiskToDiskPartition (references), MSCluster_DiskPartition: the size of a
    /// role's disk resources; optional - without them the sizes are null</summary>
    public WmiRows ResourceDisks { get; init; } = WmiRows.Failed("not read");
    public WmiRows DiskPartitionLinks { get; init; } = WmiRows.Failed("not read");
    public WmiRows DiskPartitions { get; init; } = WmiRows.Failed("not read");
    /// <summary>MSCluster_Disk (Id, UniqueId, GptGuid, Signature) and this node's MSFT_Disk (UniqueId, Guid, Signature,
    /// FriendlyName, Manufacturer, Model): the model of a role's disks; null: not read (no disk resource)</summary>
    public WmiRows? ClusterDisks { get; init; }
    public WmiRows? LocalDisks { get; init; }
    public WmiRows? Pools { get; init; }
    public WmiRows? VirtualDisks { get; init; }
    public WmiRows? PhysicalDisks { get; init; }
    public WmiRows? StorageNodes { get; init; }
    public WmiRows? NodeDisks { get; init; }
    public WmiRows? Jobs { get; init; }
    /// <summary>How NodeDisks was read: null the class enumerated, else e.g. "per storage node" (REFERENCES OF each node)</summary>
    public string? NodeDisksSource { get; init; }
    /// <summary>Code -> name of the storage classes' status values as the machine's own class definition names them
    /// (key "MSFT_PhysicalDisk.OperationalStatus"); missing: the documented names</summary>
    public IReadOnlyDictionary<string, IReadOnlyDictionary<int, string>>? StatusNames { get; init; }
    public DateTimeOffset ReadAt { get; init; }
}

public static class ClusterInventory
{
    public const int MaxRoles = 500;
    public const int MaxResourcesPerRole = 64;
    public const int MaxCsvs = 256;
    public const int MaxDisks = 1000;
    public const int MaxJobs = 100;
    public const int MaxText = 256;

    public static readonly string[] ClusterParts = { "nodes", "roles", "csvs" };
    public static readonly string[] StorageParts = { "pools", "virtualDisks", "disks", "jobs" };

    public static ClusterInventoryReport Build(ClusterInventoryInput input)
    {
        var cluster = input.Cluster.Rows?.FirstOrDefault();
        var wmiId = ParseGuid(Text(cluster, "Id"));
        var registryId = ParseGuid(input.RegistryClusterId);
        var report = new ClusterInventoryReport
        {
            Id = wmiId ?? registryId,
            IdSource = wmiId != null ? "wmi" : registryId != null ? "registry" : null,
            Name = Text(cluster, "Name"),
            Fqdn = Text(cluster, "Fqdn"),
            S2d = ClusterDetection.S2DEnabled(cluster),
            ReadAt = input.ReadAt.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss.fffZ", CultureInfo.InvariantCulture),
        };
        report.Parts["nodes"] = Part(input.Nodes, () => Nodes(input.Nodes));
        report.Parts["roles"] = Part(input.Groups, () => Roles(input), RolesNotes(input),
            input.PreferredOwners, input.Resources, input.GroupResources, input.PossibleOwners, input.ResourceDisks, input.DiskPartitionLinks, input.DiskPartitions,
            input.ClusterDisks, input.LocalDisks);
        report.Parts["csvs"] = Part(input.Csvs, () => Csvs(input), CsvNotes(input), input.Resources, input.CsvResources);
        var names = input.StatusNames ?? new Dictionary<string, IReadOnlyDictionary<int, string>>();
        if (input.Pools is { } pools)
            report.Parts["pools"] = Part(pools, () => Pools(pools, names));
        if (input.VirtualDisks is { } vdisks)
            report.Parts["virtualDisks"] = Part(vdisks, () => VirtualDisks(vdisks, names));
        if (input.PhysicalDisks is { } pdisks)
        {
            var nodeDisks = input.NodeDisks ?? WmiRows.Failed("not read");
            var storageNodes = input.StorageNodes ?? WmiRows.Failed("not read");
            DiskNodeMatch match = new(0, 0, 0, 0);
            var part = Part(pdisks, () => Disks(pdisks, storageNodes, nodeDisks, names, out match), null, storageNodes, nodeDisks);
            if (part.Ok && !(nodeDisks.Ok && storageNodes.Ok))
                part.Notes = new() { $"disks per node unknown: {nodeDisks.Error ?? storageNodes.Error}" };
            else if (part.Ok && match.Matched < match.Disks)
                // says what was read, so a real cluster's answer can be told from here
                part.Notes = new() { $"disks per node unknown for {match.Disks - match.Matched} of {match.Disks} disks: " +
                    $"{match.Links} disk-node links read{(input.NodeDisksSource is { } src ? $" ({src})" : "")}, " +
                    $"{match.Flagged} with IsPhysicallyConnected" };
            report.Parts["disks"] = part;
        }
        if (input.Jobs is { } jobs)
            report.Parts["jobs"] = Part(jobs, () => Jobs(jobs, names));
        return report;
    }

    private static List<string>? RolesNotes(ClusterInventoryInput input)
    {
        var notes = new List<string>();
        if (!input.PreferredOwners.Ok)
            notes.Add($"preferred owners unknown: {input.PreferredOwners.Error}");
        if (!input.Resources.Ok || !input.GroupResources.Ok)
            notes.Add($"resources unknown: {input.Resources.Error ?? input.GroupResources.Error}");
        if (!input.PossibleOwners.Ok)
            notes.Add($"possible owners unknown: {input.PossibleOwners.Error}");
        if (input.ClusterDisks is { Ok: false } || input.LocalDisks is { Ok: false })
            notes.Add($"disk models unknown: {input.ClusterDisks?.Error ?? input.LocalDisks?.Error}");
        return notes.Count > 0 ? notes : null;
    }

    private static List<string>? CsvNotes(ClusterInventoryInput input) =>
        input.Csvs.Ok && input.Csvs.Rows!.Count > 0 && !(input.Resources.Ok && input.CsvResources.Ok)
            ? new() { $"owner and state unknown: {input.CsvResources.Error ?? input.Resources.Error}" } : null;

    /// <summary>A part from its main query; ms is the time of all its queries (side queries included)</summary>
    private static ClusterInventoryPart Part(WmiRows rows, Func<object> items, List<string>? notes = null, params WmiRows?[] side)
    {
        var ms = rows.Ms + side.Sum(s => s?.Ms ?? 0);
        if (!rows.Ok)
            return new ClusterInventoryPart { Ok = false, Error = Cut(rows.Error ?? "not read", ClusterDetection.MaxError), Ms = ms };
        var part = new ClusterInventoryPart { Ok = true, Ms = ms };
        part.Items = items();
        part.Notes = notes;
        return part;
    }

    // --- cluster ---

    public static List<ClusterNodeItem> Nodes(WmiRows rows) =>
        rows.Rows!.Select(r => (r, name: Text(r, "Name"))).Where(x => x.name != null)
            .Select(x =>
            {
                var state = Int(x.r, "State");
                var drain = Int(x.r, "NodeDrainStatus");
                return new ClusterNodeItem(x.name!, Text(x.r, "Id"), state, Name(NodeStates, state), drain,
                    drain is null ? null : Name(DrainStates, drain), Text(x.r, "NodeDrainTarget"));
            })
            .OrderBy(n => n.Name, StringComparer.OrdinalIgnoreCase).Take(ClusterDetection.MaxNodes).ToList();

    private static List<ClusterRoleItem> Roles(ClusterInventoryInput input)
    {
        // preferred owners: the association's rows in the order the cluster returned them (group -> node)
        Dictionary<string, List<string>>? preferred = null;
        if (input.PreferredOwners.Ok)
        {
            preferred = new(StringComparer.OrdinalIgnoreCase);
            foreach (var row in input.PreferredOwners.Rows!)
            {
                var group = KeyValue(Text(row, "GroupComponent", int.MaxValue));
                var node = KeyValue(Text(row, "PartComponent", int.MaxValue));
                if (group == null || node == null)
                    continue;
                var list = preferred.TryGetValue(group, out var l) ? l : preferred[group] = new();
                if (!list.Contains(node, StringComparer.OrdinalIgnoreCase) && list.Count < ClusterDetection.MaxNodes)
                    list.Add(Cut(node, MaxText));
            }
        }
        Dictionary<string, List<ClusterResourceItem>>? resources = null;
        if (input.Resources.Ok && input.GroupResources.Ok)
        {
            var byName = new Dictionary<string, IReadOnlyDictionary<string, object?>>(StringComparer.OrdinalIgnoreCase);
            foreach (var r in input.Resources.Rows!)
                if (Text(r, "Name") is { } n) byName.TryAdd(n, r);
            var sizes = DiskSizes(input);
            Dictionary<string, List<string>>? possible = null;
            if (input.PossibleOwners.Ok)
            {
                possible = new(StringComparer.OrdinalIgnoreCase);
                foreach (var row in input.PossibleOwners.Rows!)
                {
                    var res = KeyValue(Text(row, "GroupComponent", int.MaxValue));
                    var owner = KeyValue(Text(row, "PartComponent", int.MaxValue));
                    if (res == null || owner == null)
                        continue;
                    var owners = possible.TryGetValue(res, out var o) ? o : possible[res] = new();
                    if (owners.Count < ClusterDetection.MaxNodes)
                        owners.Add(Cut(owner, MaxText));
                }
            }
            var models = DiskModels(input);
            resources = new(StringComparer.OrdinalIgnoreCase);
            foreach (var row in input.GroupResources.Rows!)
            {
                var group = KeyValue(Text(row, "GroupComponent", int.MaxValue));
                var name = KeyValue(Text(row, "PartComponent", int.MaxValue));
                if (group == null || name == null)
                    continue;
                byName.TryGetValue(name, out var r);
                var list = resources.TryGetValue(group, out var l) ? l : resources[group] = new();
                var state = Int(r, "State");
                if (list.Count < MaxResourcesPerRole)
                    list.Add(Resource(new ClusterResourceItem(Cut(name, MaxText), Text(r, "Type"), state, Name(ResourceStates, state),
                        sizes != null && sizes.TryGetValue(name, out var size) ? size : null)
                    {
                        PossibleOwners = possible == null ? null : possible.TryGetValue(name, out var po) ? po : new(),
                    }, r, models != null && models.TryGetValue(name, out var model) ? model : null));
            }
        }
        var roles = new List<ClusterRoleItem>();
        foreach (var g in input.Groups.Rows!)
        {
            var name = Text(g, "Name");
            if (name == null)
                continue;
            var id = Text(g, "Id");
            var type = Int(g, "GroupType");
            var state = Int(g, "State");
            var failback = Int(g, "AutoFailbackType");
            List<string>? owners = preferred == null ? null
                : preferred.TryGetValue(name, out var p) || (id != null && preferred.TryGetValue(id, out p)) ? p : new();
            List<ClusterResourceItem>? res = resources == null ? null
                : (resources.TryGetValue(name, out var rs) || (id != null && resources.TryGetValue(id, out rs)) ? rs : new())
                    .OrderBy(x => x.Name, StringComparer.OrdinalIgnoreCase).ToList();
            roles.Add(new ClusterRoleItem(name, id, type, Name(GroupTypes, type), Bool(g, "IsCore") == true || type is >= 1 and <= 5,
                state, Name(GroupStates, state), Text(g, "OwnerNode"), owners,
                failback is null ? null : failback != 0, Int(g, "FailbackWindowStart"), Int(g, "FailbackWindowEnd"),
                Int(g, "Priority"), Strings(g, "AntiAffinityClassNames"), res));
            if (roles.Count >= MaxRoles)
                break;
        }
        return roles.OrderBy(r => r.IsCore).ThenBy(r => r.Name, StringComparer.OrdinalIgnoreCase).ToList();
    }

    /// <summary>A disk resource's size: resource -> disk (MSCluster_ResourceToDisk) -> its partitions
    /// (MSCluster_DiskToDiskPartition) -> MSCluster_DiskPartition.TotalSize (MB), summed; null when not readable</summary>
    private static Dictionary<string, long>? DiskSizes(ClusterInventoryInput input)
    {
        if (!(input.ResourceDisks.Ok && input.DiskPartitionLinks.Ok && input.DiskPartitions.Ok))
            return null;
        var partitions = Index(input.DiskPartitions.Rows!, "Path");
        var perDisk = new Dictionary<string, long>(StringComparer.OrdinalIgnoreCase);
        foreach (var link in input.DiskPartitionLinks.Rows!)
        {
            var disk = RelPath(Ref(link, "MSCluster_Disk"));
            if (disk == null || Lookup(partitions, Ref(link, "MSCluster_DiskPartition")) is not { } p || Long(p, "TotalSize") is not { } mb)
                continue;
            perDisk[disk] = (perDisk.TryGetValue(disk, out var sum) ? sum : 0) + mb * 1024 * 1024;
        }
        var sizes = new Dictionary<string, long>(StringComparer.OrdinalIgnoreCase);
        foreach (var link in input.ResourceDisks.Rows!)
            if (KeyValue(Ref(link, "MSCluster_Resource")) is { } resource && RelPath(Ref(link, "MSCluster_Disk")) is { } disk
                && perDisk.TryGetValue(disk, out var size))
                sizes[resource] = (sizes.TryGetValue(resource, out var s) ? s : 0) + size;
        return sizes;
    }

    /// <summary>The resource types whose private properties are read (MSCluster_Resource.PrivateProperties)</summary>
    public static bool IsAddress(string? type) => type is "IP Address" or "IPv6 Address" or "IPv6 Tunnel Address";
    public static bool IsNetworkName(string? type) => type is "Network Name" or "Distributed Network Name";
    public const string DiskType = "Physical Disk";

    /// <summary>A resource with what its type adds: an IP address (Address, SubnetMask / PrefixLength, EnableDhcp), a network
    /// name (DnsName), a disk's model (from DiskModels)</summary>
    private static ClusterResourceItem Resource(ClusterResourceItem item, IReadOnlyDictionary<string, object?>? row,
        (string Model, bool Virtual)? model)
    {
        var props = Value(row, "PrivateProperties") as IReadOnlyDictionary<string, object?>;
        if (IsAddress(item.Type) && props != null && Text(props, "Address") is { } address)
        {
            var parsed = System.Net.IPAddress.TryParse(address, out var ip) ? ip : null;
            var ipv6 = item.Type!.StartsWith("IPv6", StringComparison.Ordinal) || parsed?.AddressFamily == System.Net.Sockets.AddressFamily.InterNetworkV6;
            var mask = ipv6 ? null : Text(props, "SubnetMask");
            return item with
            {
                Address = address, Ipv6 = ipv6, SubnetMask = mask,
                PrefixLength = ipv6 ? Int(props, "PrefixLength") is { } p and >= 0 and <= 128 ? p : null : MaskBits(mask),
                Dhcp = ipv6 ? null : Bool(props, "EnableDhcp"),
            };
        }
        if (IsNetworkName(item.Type) && props != null && (Text(props, "DnsName") ?? Text(props, "Name")) is { } dns)
            return item with { DnsName = dns };
        if (item.Type == DiskType && model is { } m)
            return item with { Model = m.Model, VirtualDisk = m.Virtual };
        return item;
    }

    /// <summary>255.255.255.0 -> 24; null when not a contiguous IPv4 mask</summary>
    public static int? MaskBits(string? mask)
    {
        if (mask == null || !System.Net.IPAddress.TryParse(mask, out var ip) || ip.AddressFamily != System.Net.Sockets.AddressFamily.InterNetwork)
            return null;
        var b = ip.GetAddressBytes();
        var bits = (uint)(b[0] << 24 | b[1] << 16 | b[2] << 8 | b[3]);
        var n = System.Numerics.BitOperations.PopCount(bits);
        return n == 0 && bits == 0 || bits == uint.MaxValue << (32 - n) ? n : null;
    }

    /// <summary>A disk resource's model: resource -> MSCluster_Disk (MSCluster_ResourceToDisk) -> this node's MSFT_Disk by its
    /// UniqueId (the disk's VPD page 0x83, the same on every node), else its GPT Guid or MBR Signature. null when not read.</summary>
    private static Dictionary<string, (string Model, bool Virtual)>? DiskModels(ClusterInventoryInput input)
    {
        if (input.ClusterDisks is not { Ok: true } clusterDisks || input.LocalDisks is not { Ok: true } localDisks || !input.ResourceDisks.Ok)
            return null;
        var byId = new Dictionary<string, (string, bool)>(StringComparer.OrdinalIgnoreCase);
        foreach (var d in localDisks.Rows!)
        {
            var friendly = Text(d, "FriendlyName");
            var maker = Text(d, "Manufacturer");
            var model = Text(d, "Model");
            var name = friendly ?? string.Join(" ", new[] { maker, model }.Where(x => x != null));
            if (name.Length == 0)
                continue;
            // a Hyper-V virtual disk: FriendlyName "Msft Virtual Disk" (Manufacturer Msft, Model Virtual Disk)
            var all = $"{maker} {model} {friendly}";
            var value = (name, all.Contains("Msft", StringComparison.OrdinalIgnoreCase) && all.Contains("Virtual Disk", StringComparison.OrdinalIgnoreCase));
            foreach (var key in DiskKeys(Text(d, "UniqueId", int.MaxValue), Text(d, "Guid"), Long(d, "Signature")))
                byId.TryAdd(key, value);
        }
        var clusterIndex = Index(clusterDisks.Rows!, "Id");
        var models = new Dictionary<string, (string, bool)>(StringComparer.OrdinalIgnoreCase);
        foreach (var link in input.ResourceDisks.Rows!)
        {
            if (KeyValue(Ref(link, "MSCluster_Resource")) is not { } resource || Lookup(clusterIndex, Ref(link, "MSCluster_Disk")) is not { } disk)
                continue;
            foreach (var key in DiskKeys(Text(disk, "UniqueId", int.MaxValue), Text(disk, "GptGuid"), Long(disk, "Signature")))
                if (byId.TryGetValue(key, out var m)) { models.TryAdd(resource, m); break; }
        }
        return models;
    }

    private static IEnumerable<string> DiskKeys(string? uniqueId, string? guid, long? signature)
    {
        if (uniqueId != null)
            yield return "u:" + uniqueId;
        if (ParseGuid(guid) is { } g)
            yield return "g:" + g;
        if (signature is { } s and not 0)
            yield return "s:" + s.ToString(CultureInfo.InvariantCulture);
    }

    private static List<ClusterCsvItem> Csvs(ClusterInventoryInput input)
    {
        // the CSV's owner node and state are its cluster resource's: MSCluster_ClusterSharedVolumeToResource links the CSV
        // (its Name is the mount path, C:\ClusterStorage\Volume1) to the resource ("Cluster Virtual Disk (Volume1)")
        var resources = new Dictionary<string, IReadOnlyDictionary<string, object?>>(StringComparer.OrdinalIgnoreCase);
        if (input.Resources.Ok)
            foreach (var r in input.Resources.Rows!)
                if (Text(r, "Name") is { } n) resources.TryAdd(n, r);
        var csvs = input.Csvs.Rows!;
        var byCsv = new Dictionary<IReadOnlyDictionary<string, object?>, string>(ReferenceEqualityComparer.Instance);
        if (input.CsvResources.Ok)
        {
            var index = Index(csvs, "Name");
            foreach (var link in input.CsvResources.Rows!)
                if (Lookup(index, Ref(link, "MSCluster_ClusterSharedVolume")) is { } c && KeyValue(Ref(link, "MSCluster_Resource")) is { } res)
                    byCsv.TryAdd(c, res);
        }
        return csvs.Select(c => (c, name: Text(c, "Name"))).Where(x => x.name != null).Take(MaxCsvs)
            .Select(x =>
            {
                // the resource by the association; a CSV named like its resource (older fixtures, other versions) by name
                var resource = byCsv.TryGetValue(x.c, out var res) ? res : resources.ContainsKey(x.name!) ? x.name : null;
                var r = resource != null && resources.TryGetValue(resource, out var row) ? row : null;
                var fault = Int(x.c, "FaultState");
                var state = Int(r, "State");
                return new ClusterCsvItem(x.name!, Text(x.c, "VolumeName"), fault, Name(CsvFaultStates, fault), Int(x.c, "BackupState"),
                    Text(r, "OwnerNode"), state, Name(ResourceStates, state), resource is null ? null : Cut(resource, MaxText));
            })
            .OrderBy(c => c.Name, StringComparer.OrdinalIgnoreCase).ToList();
    }

    // --- storage (S2D) ---

    private static List<StoragePoolItem> Pools(WmiRows rows, IReadOnlyDictionary<string, IReadOnlyDictionary<int, string>> names) =>
        rows.Rows!.Where(p => Bool(p, "IsPrimordial") != true)
            .Select(p =>
            {
                var health = Int(p, "HealthStatus");
                return new StoragePoolItem(Text(p, "FriendlyName") ?? Text(p, "ObjectId") ?? "?", health, Name(Health, health),
                    Statuses(p, names, "MSFT_StoragePool"), Bool(p, "IsReadOnly"), Long(p, "Size"), Long(p, "AllocatedSize"));
            }).ToList();

    private static List<VirtualDiskItem> VirtualDisks(WmiRows rows, IReadOnlyDictionary<string, IReadOnlyDictionary<int, string>> names) =>
        rows.Rows!.Select(v =>
            {
                var health = Int(v, "HealthStatus");
                return new VirtualDiskItem(Text(v, "FriendlyName") ?? Text(v, "ObjectId") ?? "?", health, Name(Health, health),
                    Statuses(v, names, "MSFT_VirtualDisk"), Text(v, "ResiliencySettingName"), Long(v, "Size"), Long(v, "FootprintOnPool"),
                    Ints(v, "OperationalStatus"));
            })
            .OrderBy(v => v.Name, StringComparer.OrdinalIgnoreCase).Take(MaxRoles).ToList();

    /// <summary>The pool's disks (CannotPoolReason "In a Pool"), grouped by the storage node they are physically connected to
    /// (MSFT_StorageNodeToPhysicalDisk: IsPhysicallyConnected when the class has it, else the only node a disk is linked to).
    /// A disk or node is matched by its object path (__RELPATH) or its ObjectId.</summary>
    public static List<StorageNodeDisks> Disks(WmiRows disks, WmiRows storageNodes, WmiRows nodeDisks,
        IReadOnlyDictionary<string, IReadOnlyDictionary<int, string>> names, out DiskNodeMatch match)
    {
        var pooled = PooledDisks(disks);
        var items = new Dictionary<IReadOnlyDictionary<string, object?>, PhysicalDiskItem>(ReferenceEqualityComparer.Instance);
        foreach (var d in pooled)
        {
            var health = Int(d, "HealthStatus");
            var statuses = Statuses(d, names, "MSFT_PhysicalDisk");
            // by the codes, never by the (possibly localized) names: starting, in or stopping maintenance
            var codes = Ints(d, "OperationalStatus");
            var inMaintenance = codes.Contains(StatusCode.InMaintenance);
            var maintenance = inMaintenance || codes.Contains(StatusCode.StartingMaintenance) || codes.Contains(StatusCode.StoppingMaintenance);
            var usage = Int(d, "Usage");
            var media = Int(d, "MediaType");
            var bus = Int(d, "BusType");
            items[d] = new PhysicalDiskItem(Text(d, "FriendlyName") ?? "?", Text(d, "SerialNumber"), health, Name(Health, health),
                statuses, usage is null ? null : OwnName(names, "MSFT_PhysicalDisk.Usage", DiskUsage, usage),
                media is null ? null : OwnName(names, "MSFT_PhysicalDisk.MediaType", MediaTypes, media), maintenance,
                bus is null ? null : OwnName(names, "MSFT_PhysicalDisk.BusType", BusTypes, bus), Long(d, "Size"),
                Int(d, "EnclosureNumber"), Int(d, "SlotNumber"), codes, inMaintenance);
        }
        var node = DiskNodes(pooled, storageNodes, nodeDisks, out match);
        return items.GroupBy(kv => node.TryGetValue(kv.Key, out var n) ? n : null)
            .Select(g =>
            {
                var list = g.Select(kv => kv.Value)
                    .OrderBy(d => d.Ok).ThenBy(d => d.Name, StringComparer.OrdinalIgnoreCase).ThenBy(d => d.Serial).ToList();
                return new StorageNodeDisks(g.Key, list.Count, list.Count(d => d.Health == 0), list.Count(d => d.Health == 1),
                    list.Count(d => d.Health == 2), list.Count(d => d.Health is null or 5), list.Count(d => d.Maintenance), list,
                    list.Count(d => d.InMaintenance));
            })
            .OrderBy(g => g.Name == null).ThenBy(g => g.Name, StringComparer.OrdinalIgnoreCase).ToList();
    }

    private static List<IReadOnlyDictionary<string, object?>> PooledDisks(WmiRows disks) =>
        // 2 = In a Pool: the boot disk and spare drives are not
        // one row per disk: a disk the provider lists twice (same ObjectId, else UniqueId) is counted once
        disks.Rows!.Where(d => Ints(d, "CannotPoolReason").Contains(2))
            .DistinctBy(d => Text(d, "ObjectId", int.MaxValue) ?? Text(d, "UniqueId", int.MaxValue) ?? System.Guid.NewGuid().ToString())
            .Take(MaxDisks).ToList();

    /// <summary>How the disks were matched to their nodes: pooled disks, those with a node, links read, links with
    /// IsPhysicallyConnected</summary>
    public readonly record struct DiskNodeMatch(int Disks, int Matched, int Links, int Flagged);

    /// <summary>Pooled disks whose node is not known from these answers (the probe then reads the links per node)</summary>
    public static DiskNodeMatch MatchDiskNodes(WmiRows disks, WmiRows storageNodes, WmiRows nodeDisks)
    {
        if (!(disks.Ok && storageNodes.Ok && nodeDisks.Ok))
            return new(0, 0, 0, 0);
        DiskNodes(PooledDisks(disks), storageNodes, nodeDisks, out var match);
        return match;
    }

    private static Dictionary<IReadOnlyDictionary<string, object?>, string?> DiskNodes(
        List<IReadOnlyDictionary<string, object?>> pooled, WmiRows storageNodes, WmiRows nodeDisks, out DiskNodeMatch match)
    {
        var node = new Dictionary<IReadOnlyDictionary<string, object?>, string?>(ReferenceEqualityComparer.Instance);
        int links = 0, flagged = 0;
        if (nodeDisks.Ok && storageNodes.Ok)
        {
            var diskIndex = Index(pooled, "ObjectId");
            var nodeIndex = Index(storageNodes.Rows!, "ObjectId");
            var found = new Dictionary<IReadOnlyDictionary<string, object?>, List<(string node, bool? connected)>>(ReferenceEqualityComparer.Instance);
            foreach (var row in nodeDisks.Rows!)
            {
                links++;
                var connected = Bool(row, "IsPhysicallyConnected");
                if (connected != null)
                    flagged++;
                var disk = Lookup(diskIndex, Ref(row, "MSFT_PhysicalDisk") ?? Text(row, "PhysicalDisk", int.MaxValue));
                var sn = Lookup(nodeIndex, Ref(row, "MSFT_StorageNode") ?? Text(row, "StorageNode", int.MaxValue));
                if (disk == null || sn == null || Text(sn, "Name") is not { } name)
                    continue;
                (found.TryGetValue(disk, out var l) ? l : found[disk] = new()).Add((ShortName(name), connected));
            }
            foreach (var (disk, list) in found)
            {
                var hasFlag = list.Any(x => x.connected != null);
                var candidates = list.Where(x => !hasFlag || x.connected == true).Select(x => x.node)
                    .Distinct(StringComparer.OrdinalIgnoreCase).ToList();
                if (candidates.Count == 1)
                    node[disk] = candidates[0];
            }
        }
        match = new(pooled.Count, node.Count, links, flagged);
        return node;
    }

    /// <summary>Rows by their object path (__RELPATH, without server and namespace) and by their key property</summary>
    private static Dictionary<string, IReadOnlyDictionary<string, object?>> Index(IEnumerable<IReadOnlyDictionary<string, object?>> rows, string key)
    {
        var index = new Dictionary<string, IReadOnlyDictionary<string, object?>>(StringComparer.OrdinalIgnoreCase);
        foreach (var row in rows)
        {
            if (RelPath(Text(row, "__RELPATH", int.MaxValue)) is { } path)
                index.TryAdd(path, row);
            if (Text(row, key, int.MaxValue) is { } value)
                index.TryAdd(value, row);
        }
        return index;
    }

    /// <summary>The row a reference points to: by its path, else by its key value</summary>
    private static IReadOnlyDictionary<string, object?>? Lookup(Dictionary<string, IReadOnlyDictionary<string, object?>> index, string? reference)
    {
        if (reference == null)
            return null;
        if (RelPath(reference) is { } path && index.TryGetValue(path, out var row))
            return row;
        return KeyValue(reference) is { } key && index.TryGetValue(key, out row) ? row : null;
    }

    /// <summary>An association row's reference to an object of this class (whatever the reference property is called)</summary>
    public static string? Ref(IReadOnlyDictionary<string, object?>? row, string cls) =>
        row?.Values.OfType<string>().FirstOrDefault(v => RelPath(v) is { } r && r.StartsWith(cls + ".", StringComparison.OrdinalIgnoreCase));

    /// <summary>An object path without server and namespace: `\\H\root\ns:Class.Key="v"` -> `Class.Key="v"`</summary>
    public static string? RelPath(string? path)
    {
        if (string.IsNullOrEmpty(path))
            return null;
        var quote = path.IndexOf('"');
        var end = quote < 0 ? path.Length : quote;
        var colon = end == 0 ? -1 : path.LastIndexOf(':', end - 1);
        return colon >= 0 ? path[(colon + 1)..] : path;
    }

    private static List<StorageJobItem> Jobs(WmiRows rows, IReadOnlyDictionary<string, IReadOnlyDictionary<int, string>> names) =>
        rows.Rows!.Select(j =>
            {
                var state = Int(j, "JobState");
                var stateName = names.TryGetValue("MSFT_StorageJob.JobState", out var map) && state is { } s && map.TryGetValue(s, out var n)
                    ? n : Name(JobStates, state);
                return new StorageJobItem(Text(j, "Name") ?? "?", state, stateName, state is 3 or 4, Int(j, "PercentComplete"),
                    Long(j, "BytesProcessed"), Long(j, "BytesTotal"));
            })
            // finished jobs (Completed, Terminated, Killed) are left out: what runs or waits
            .Where(j => j.State is not (7 or 8 or 9))
            .Take(MaxJobs).ToList();

    // --- status names ---

    public static readonly IReadOnlyDictionary<int, string> NodeStates = new Dictionary<int, string>
    { [-1] = "Unknown", [0] = "Up", [1] = "Down", [2] = "Paused", [3] = "Joining" };
    public static readonly IReadOnlyDictionary<int, string> DrainStates = new Dictionary<int, string>
    { [0] = "Not initiated", [1] = "In progress", [2] = "Completed", [3] = "Failed" };
    public static readonly IReadOnlyDictionary<int, string> GroupStates = new Dictionary<int, string>
    { [-1] = "Unknown", [0] = "Online", [1] = "Offline", [2] = "Failed", [3] = "Partial online", [4] = "Pending" };
    public static readonly IReadOnlyDictionary<int, string> ResourceStates = new Dictionary<int, string>
    { [-1] = "Unknown", [0] = "Inherited", [1] = "Initializing", [2] = "Online", [3] = "Offline", [4] = "Failed",
      [128] = "Pending", [129] = "Online pending", [130] = "Offline pending" };
    public static readonly IReadOnlyDictionary<int, string> CsvFaultStates = new Dictionary<int, string>
    { [0] = "No faults", [1] = "Redirected access", [2] = "No access", [4] = "In maintenance" };
    /// <summary>CLUSGROUP_TYPE (clusapi.h), https://learn.microsoft.com/en-us/windows/win32/api/clusapi/ne-clusapi-clusgroup_type:
    /// the values as documented there; ClusGroupTypeCoreSddc and ClusGroupTypeUserManager follow
    /// ClusGroupTypeInfrastructureFileServer = 122 in the documented declaration without a value of their own, so by C's
    /// enum rule they are 123 and 124 (Windows names those groups "SDDC Group" and "User Manager Group"). Values after
    /// them are not named here: "Unknown (n)".</summary>
    public static readonly IReadOnlyDictionary<int, string> GroupTypes = new Dictionary<int, string>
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
    public static readonly IReadOnlyDictionary<int, string> Health = new Dictionary<int, string>
    { [0] = "Healthy", [1] = "Warning", [2] = "Unhealthy", [5] = "Unknown" };
    public static readonly IReadOnlyDictionary<int, string> DiskUsage = new Dictionary<int, string>
    { [0] = "Unknown", [1] = "Auto-Select", [2] = "Manual-Select", [3] = "Hot Spare", [4] = "Retired", [5] = "Journal" };
    public static readonly IReadOnlyDictionary<int, string> MediaTypes = new Dictionary<int, string>
    { [0] = "Unspecified", [3] = "HDD", [4] = "SSD", [5] = "SCM" };
    /// <summary>MSFT_PhysicalDisk.BusType as documented; the machine's own class definition wins</summary>
    public static readonly IReadOnlyDictionary<int, string> BusTypes = new Dictionary<int, string>
    {
        [0] = "Unknown", [1] = "SCSI", [2] = "ATAPI", [3] = "ATA", [4] = "1394", [5] = "SSA", [6] = "Fibre Channel", [7] = "USB",
        [8] = "RAID", [9] = "iSCSI", [10] = "SAS", [11] = "SATA", [12] = "SD", [13] = "MMC", [15] = "File Backed Virtual",
        [16] = "Storage Spaces", [17] = "NVMe",
    };
    public static readonly IReadOnlyDictionary<int, string> JobStates = new Dictionary<int, string>
    { [2] = "New", [3] = "Starting", [4] = "Running", [5] = "Suspended", [6] = "Shutting Down", [7] = "Completed",
      [8] = "Terminated", [9] = "Killed", [10] = "Exception", [11] = "Service", [12] = "Query Pending" };
    /// <summary>The documented OperationalStatus values of the storage objects (pool, virtual disk, physical disk); the
    /// machine's own class definition (StatusNames) wins - it also names the values Microsoft does not document, such as
    /// "In Maintenance Mode"</summary>
    public static readonly IReadOnlyDictionary<int, string> OperationalStatuses = new Dictionary<int, string>
    {
        [0] = "Unknown", [1] = "Other", [2] = "OK", [3] = "Degraded", [4] = "Stressed", [5] = "Predictive Failure", [6] = "Error",
        [7] = "Non-Recoverable Error", [8] = "Starting", [9] = "Stopping", [10] = "Stopped", [11] = "In Service",
        [12] = "No Contact", [13] = "Lost Communication", [14] = "Aborted", [15] = "Dormant", [16] = "Supporting Entity in Error",
        [17] = "Completed", [18] = "Power Mode", [19] = "Relocating", [0xD002] = "Detached", [0xD003] = "Incomplete",
        [0xD004] = "Failed Media", [0xD005] = "Split", [0xD006] = "Stale Metadata", [0xD007] = "IO Error",
        [0xD008] = "Unrecognized Metadata", [0x8000] = "Majority Disks Unhealthy", [0x8001] = "Minority Disks Unhealthy",
    };

    private static List<string> Statuses(IReadOnlyDictionary<string, object?> row, IReadOnlyDictionary<string, IReadOnlyDictionary<int, string>> names, string cls)
    {
        names.TryGetValue(cls + ".OperationalStatus", out var own);
        return Ints(row, "OperationalStatus").Select(code =>
            own != null && own.TryGetValue(code, out var n) ? n
            : OperationalStatuses.TryGetValue(code, out var d) ? d
            : $"0x{code:X4}").Distinct().ToList();
    }

    /// <summary>A class definition's ValueMap/Values qualifiers as code -> name ("0xD00D" or "53261"; ranges ".." skipped)</summary>
    public static IReadOnlyDictionary<int, string> ValueNames(string[]? valueMap, string[]? values)
    {
        var map = new Dictionary<int, string>();
        if (valueMap == null || values == null)
            return map;
        for (var i = 0; i < Math.Min(valueMap.Length, values.Length); i++)
        {
            var v = valueMap[i].Trim();
            int code;
            if (v.StartsWith("0x", StringComparison.OrdinalIgnoreCase)
                    ? int.TryParse(v[2..], NumberStyles.HexNumber, CultureInfo.InvariantCulture, out code)
                    : int.TryParse(v, NumberStyles.Integer, CultureInfo.InvariantCulture, out code))
                if (!string.IsNullOrWhiteSpace(values[i]))
                    map.TryAdd(code, Cut(values[i].Trim(), 64));
        }
        return map;
    }

    /// <summary>The machine's own name for a code (its class definition, key "Class.Property"), else the documented one</summary>
    private static string OwnName(IReadOnlyDictionary<string, IReadOnlyDictionary<int, string>> names, string key,
        IReadOnlyDictionary<int, string> documented, int? code) =>
        code is { } c && names.TryGetValue(key, out var own) && own.TryGetValue(c, out var n) ? n : Name(documented, code);

    private static string Name(IReadOnlyDictionary<int, string> names, int? code) =>
        code is null ? "Unknown" : names.TryGetValue(code.Value, out var n) ? n : $"Unknown ({code})";

    // --- WMI values ---

    /// <summary>The key value of a WMI object path: `MSCluster_Node.Name="N1"` -> N1, a storage path
    /// `...MSFT_PhysicalDisk.ObjectId="{1}\\\\H\\root/...:PD:{x}\""` -> its unescaped ObjectId; null when there is none</summary>
    public static string? KeyValue(string? path)
    {
        if (string.IsNullOrEmpty(path))
            return null;
        var colon = path.IndexOf(':');  // \\HOST\root\ns:Class.Key="..." - the class starts after the namespace
        var dot = path.IndexOf('.', colon < 0 ? 0 : colon);
        var eq = dot < 0 ? -1 : path.IndexOf("=\"", dot, StringComparison.Ordinal);
        if (eq < 0)
            return null;
        var sb = new System.Text.StringBuilder();
        for (var i = eq + 2; i < path.Length; i++)
        {
            var ch = path[i];
            if (ch == '\\' && i + 1 < path.Length)
            {
                sb.Append(path[++i]);
                continue;
            }
            if (ch == '"')
                return sb.ToString();
            sb.Append(ch);
        }
        return null;
    }

    private static string ShortName(string name)
    {
        var dot = name.IndexOf('.');
        return Cut(dot > 0 ? name[..dot] : name, MaxText);
    }

    private static string? ParseGuid(string? text) =>
        System.Guid.TryParse(text?.Trim('{', '}', ' '), out var g) && g != System.Guid.Empty ? g.ToString("D") : null;

    private static object? Value(IReadOnlyDictionary<string, object?>? row, string name) =>
        row != null && row.TryGetValue(name, out var v) ? v : null;

    private static string? Text(IReadOnlyDictionary<string, object?>? row, string name, int max = MaxText)
    {
        var value = Value(row, name);
        if (value == null || value is Array)
            return null;
        var text = Convert.ToString(value, CultureInfo.InvariantCulture)?.Trim();
        return string.IsNullOrEmpty(text) ? null : Cut(text, max);
    }

    private static long? Long(IReadOnlyDictionary<string, object?>? row, string name) => Value(row, name) switch
    {
        null => null,
        string s => long.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out var n) ? n : null,
        bool => null,
        IConvertible c => SafeLong(c),
        _ => null,
    };

    private static int? Int(IReadOnlyDictionary<string, object?>? row, string name) =>
        Long(row, name) is { } n && n >= int.MinValue && n <= int.MaxValue ? (int)n
        : Value(row, name) is uint u ? unchecked((int)u) : null;

    private static bool? Bool(IReadOnlyDictionary<string, object?>? row, string name) => Value(row, name) switch
    {
        bool b => b,
        string s when bool.TryParse(s, out var b) => b,
        _ => Long(row, name) is { } n ? n != 0 : null,
    };

    private static List<int> Ints(IReadOnlyDictionary<string, object?>? row, string name)
    {
        var value = Value(row, name);
        if (value is not Array array)
            return Int(row, name) is { } single ? new() { single } : new();
        var list = new List<int>();
        foreach (var item in array)
            if (item is IConvertible c && item is not string && SafeLong(c) is { } n)
                list.Add((int)n);
        return list;
    }

    private static List<string> Strings(IReadOnlyDictionary<string, object?>? row, string name) =>
        Value(row, name) is Array array
            ? array.OfType<object>().Select(o => Convert.ToString(o, CultureInfo.InvariantCulture)?.Trim())
                .Where(s => !string.IsNullOrEmpty(s)).Select(s => Cut(s!, MaxText)).Take(32).ToList()
            : new();

    private static long? SafeLong(IConvertible c)
    {
        try { return c.ToInt64(CultureInfo.InvariantCulture); }
        catch (Exception ex) when (ex is FormatException or InvalidCastException or OverflowException) { return null; }
    }

    private static string Cut(string text, int max) => text.Length > max ? text[..max] : text;
}
