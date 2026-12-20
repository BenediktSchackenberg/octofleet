namespace OctofleetAgent.Service.Cluster.Run;

/// <summary>One part of what the agent read of its cluster: the items, or why they could not be read (never "healthy"
/// when unknown)</summary>
public sealed record SnapshotPart<T>(List<T>? Items, string? Error, List<string>? Notes = null)
{
    public bool Ok => Items != null;
    public static SnapshotPart<T> Of(params T[] items) => new(items.ToList(), null);
    public static SnapshotPart<T> Failed(string error) => new(null, error);
}

/// <summary>
/// The cluster as one node read it right now, for the run's checks: nodes, roles (owner, preferred owners, resources) and,
/// with S2D, virtual disks, the pool, the pool's disks per storage node (scale unit), the storage jobs and the Health
/// Service's faults (Q1). Built from the
/// read-only cluster inventory (ClusterInventory, WMI SELECTs only); fakes build it directly in the tests.
/// </summary>
public sealed record ClusterSnapshot(
    string? Id, string? Name, bool? S2d,
    SnapshotPart<ClusterNodeItem> Nodes,
    SnapshotPart<ClusterRoleItem> Roles,
    SnapshotPart<VirtualDiskItem>? VirtualDisks = null,
    SnapshotPart<StoragePoolItem>? Pools = null,
    SnapshotPart<StorageNodeDisks>? Disks = null,
    SnapshotPart<StorageJobItem>? Jobs = null,
    SnapshotPart<ClusterCsvItem>? Csvs = null,
    SnapshotPart<HealthFaultItem>? Faults = null)
{
    /// <summary>This node's own values (memory, VMs, PowerShell lockdown); null: not read</summary>
    public NodeLocalReport? Local { get; init; }

    /// <summary>Query time per part (ms), as the inventory read measured it</summary>
    public Dictionary<string, long> PartMs { get; init; } = new();

    /// <summary>From the inventory report: a part that is missing, failed or of another shape is unknown with the reason</summary>
    public static ClusterSnapshot From(ClusterInventoryReport report)
    {
        SnapshotPart<T>? Part<T>(string name, bool optional)
        {
            if (!report.Parts.TryGetValue(name, out var part))
                return optional ? null : SnapshotPart<T>.Failed("not read");
            if (!part.Ok)
                return SnapshotPart<T>.Failed(part.Error ?? "not read");
            return part.Items is IEnumerable<T> items
                ? new SnapshotPart<T>(items.ToList(), null, part.Notes)
                : SnapshotPart<T>.Failed("not read: unexpected answer");
        }
        return new ClusterSnapshot(report.Id, report.Name, report.S2d,
            Part<ClusterNodeItem>("nodes", false)!, Part<ClusterRoleItem>("roles", false)!,
            Part<VirtualDiskItem>("virtualDisks", true), Part<StoragePoolItem>("pools", true),
            Part<StorageNodeDisks>("disks", true), Part<StorageJobItem>("jobs", true), Part<ClusterCsvItem>("csvs", true),
            Part<HealthFaultItem>("faults", true))
        {
            PartMs = report.Parts.ToDictionary(p => p.Key, p => p.Value.Ms),
        };
    }
}
