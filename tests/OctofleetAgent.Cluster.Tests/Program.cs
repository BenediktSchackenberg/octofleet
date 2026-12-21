using System.Diagnostics;
using System.Text.Json;
using OctofleetAgent.Service.Cluster;

// Self-contained checks: the failover cluster inventory built from fixture WMI answers (invented names).
var failures = 0;
void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}
// Settings -> Failover clusters: the detail switch from the live-data answer (DetailSwitchChecks.cs)
DetailSwitchChecks.Run(Assert);
// C9-4: every CIM/WMI code pinned to the vendor's table (CodeTableChecks.cs)
CodeTableChecks.Run(Assert);

Dictionary<string, object?> Row(params (string Key, object? Value)[] values)
{
    var row = new Dictionary<string, object?>(StringComparer.OrdinalIgnoreCase);
    foreach (var (k, v) in values) row[k] = v;
    return row;
}
// WMI escapes backslashes and quotes in a key value
string Esc(string value) => value.Replace("\\", "\\\\").Replace("\"", "\\\"");
string GroupPath(string name) => $"\\\\FSN1\\root\\MSCluster:MSCluster_ResourceGroup.Name=\"{Esc(name)}\"";
string NodePath(string name) => $"\\\\FSN1\\root\\MSCluster:MSCluster_Node.Name=\"{name}\"";
string ResourcePath(string name) => $"\\\\FSN1\\root\\MSCluster:MSCluster_Resource.Name=\"{Esc(name)}\"";
var json = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };
var readAt = new DateTimeOffset(2026, 12, 12, 9, 30, 0, TimeSpan.Zero);

// --- object paths ---
Assert(ClusterInventory.KeyValue(NodePath("FSN2")) == "FSN2", "a cluster object path: its key value");
Assert(ClusterInventory.KeyValue("MSCluster_ResourceGroup.Name=\"File \\\"A\\\"\"") == "File \"A\"", "escaped quotes in a key");
var diskPath = "\\\\S2N1\\ROOT\\Microsoft\\Windows\\Storage:MSFT_PhysicalDisk.ObjectId=\"{1}\\\\\\\\S2N1\\\\root/Microsoft/Windows/Storage/Providers_v2\\\\SPACES_PhysicalDisk.ObjectId=\\\"{aa}:PD:{d1}\\\"\"";
Assert(ClusterInventory.KeyValue(diskPath) == "{1}\\\\S2N1\\root/Microsoft/Windows/Storage/Providers_v2\\SPACES_PhysicalDisk.ObjectId=\"{aa}:PD:{d1}\"",
    "a storage path: the unescaped ObjectId (with its own namespace and quotes)");
Assert(ClusterInventory.KeyValue("garbage") == null && ClusterInventory.KeyValue(null) == null, "no key: null");

// --- status names from a class definition ---
// the shape Windows gives (lab read, 2026-12-20): "0xDO1C" is written with a letter O - not a number, skipped (the
// documented table names 0xD01C); a decision never depends on these names
var names = ClusterInventory.ValueNames(new[] { "0", "2", "0xD016", "53277", "0xDO1C", "..", "0xD00D" },
                                        new[] { "Unknown", "OK", "In Maintenance Mode", "Stopping Maintenance Mode", "Starting Maintenance Mode", "Reserved", " " });
Assert(names[0xD016] == "In Maintenance Mode" && names[53277] == "Stopping Maintenance Mode" && names[2] == "OK",
    "ValueMap/Values: hex and decimal codes");
Assert(!names.ContainsKey(0xD00D) && !names.Values.Contains("Starting Maintenance Mode") && names.Count == 4,
    "ranges, empty names and Windows' '0xDO1C' (letter O) skipped");

// === 1: a 2-node file server cluster, preferred owners and failback ===
var fileServer = new ClusterInventoryInput
{
    ReadAt = readAt,
    Cluster = WmiRows.Of(Row(("Name", "FSCLU"), ("Id", "{6f1c2a10-1111-4b2b-9c3d-0a1b2c3d4e5f}"), ("Fqdn", "FSCLU.example.test"), ("S2DEnabled", 0u))),
    Nodes = WmiRows.Of(Row(("Name", "FSN2"), ("Id", "2"), ("State", 0u), ("NodeDrainStatus", 0u)),
                       Row(("Name", "FSN1"), ("Id", "1"), ("State", 2u), ("NodeDrainStatus", 2u), ("NodeDrainTarget", "FSN2"))),
    Groups = WmiRows.Of(
        Row(("Name", "Cluster Group"), ("GroupType", 1u), ("IsCore", true), ("State", 0u), ("OwnerNode", "FSN2")),
        Row(("Name", "FS-DATA"), ("Id", "g1"), ("GroupType", 100u), ("State", 0u), ("OwnerNode", "FSN2"), ("AutoFailbackType", 1u),
            ("FailbackWindowStart", 22), ("FailbackWindowEnd", 5), ("Priority", 3000u), ("AntiAffinityClassNames", new[] { "fs" })),
        Row(("Name", "FS-HOME"), ("Id", "g2"), ("GroupType", 100u), ("State", 0u), ("OwnerNode", "FSN1"), ("AutoFailbackType", 0u),
            ("FailbackWindowStart", -1), ("FailbackWindowEnd", -1), ("Priority", 2000u))),
    PreferredOwners = WmiRows.Of(
        Row(("GroupComponent", GroupPath("FS-DATA")), ("PartComponent", NodePath("FSN1"))),
        Row(("GroupComponent", GroupPath("FS-DATA")), ("PartComponent", NodePath("FSN2"))),
        Row(("GroupComponent", GroupPath("FS-HOME")), ("PartComponent", NodePath("FSN1")))),
    Resources = WmiRows.Of(
        Row(("Name", "FS-DATA"), ("Type", "Network Name"), ("State", 2u)),
        Row(("Name", "File Server (\\\\FS-DATA)"), ("Type", "File Server"), ("State", 2u)),
        Row(("Name", "Cluster Disk 1"), ("Type", "Physical Disk"), ("State", 4u))),
    GroupResources = WmiRows.Of(
        Row(("GroupComponent", GroupPath("FS-DATA")), ("PartComponent", ResourcePath("FS-DATA"))),
        Row(("GroupComponent", GroupPath("FS-DATA")), ("PartComponent", ResourcePath("File Server (\\\\FS-DATA)"))),
        Row(("GroupComponent", GroupPath("FS-HOME")), ("PartComponent", ResourcePath("Cluster Disk 1")))),
    // MSCluster_ResourceToPossibleOwner: the file server's resources may run on both nodes, the disk only on FSN1
    PossibleOwners = WmiRows.Of(
        Row(("GroupComponent", ResourcePath("FS-DATA")), ("PartComponent", NodePath("FSN1"))),
        Row(("GroupComponent", ResourcePath("FS-DATA")), ("PartComponent", NodePath("FSN2"))),
        Row(("GroupComponent", ResourcePath("File Server (\\\\FS-DATA)")), ("PartComponent", NodePath("FSN1"))),
        Row(("GroupComponent", ResourcePath("File Server (\\\\FS-DATA)")), ("PartComponent", NodePath("FSN2"))),
        Row(("GroupComponent", ResourcePath("Cluster Disk 1")), ("PartComponent", NodePath("FSN1")))),
    Csvs = WmiRows.Of(),
};
var fs = ClusterInventory.Build(fileServer);
Assert(fs.Id == "6f1c2a10-1111-4b2b-9c3d-0a1b2c3d4e5f" && fs.IdSource == "wmi", "the cluster's unique Id (braces removed)");
Assert(fs.Name == "FSCLU" && fs.Fqdn == "FSCLU.example.test" && fs.S2d == false, "name, FQDN, S2D off");
Assert(fs.ReadAt == "2026-12-12T09:30:00.000Z", "read time in UTC");
Assert(fs.Parts.Keys.OrderBy(k => k).SequenceEqual(new[] { "csvs", "nodes", "roles" }), "no S2D: no storage parts");
var fsNodes = (List<ClusterNodeItem>)fs.Parts["nodes"].Items!;
Assert(fsNodes.Select(n => n.Name).SequenceEqual(new[] { "FSN1", "FSN2" }), "nodes sorted");
Assert(fsNodes[0] is { StateName: "Paused", DrainName: "Completed", DrainTarget: "FSN2" }, "a paused, drained node with its drain target");
var roles = (List<ClusterRoleItem>)fs.Parts["roles"].Items!;
var data = roles.Single(r => r.Name == "FS-DATA");
Assert(data.PreferredOwners!.SequenceEqual(new[] { "FSN1", "FSN2" }), "preferred owners in the cluster's order");
Assert(data.OwnerNode == "FSN2" && data.PreferredOwners![0] != data.OwnerNode, "FS-DATA runs on FSN2, not on its first preferred owner");
Assert(data is { AutoFailback: true, FailbackWindowStart: 22, FailbackWindowEnd: 5, Priority: 3000, TypeName: "File server", StateName: "Online" },
    "failback allowed 22-5 h, priority high, file server, online");
Assert(data.AntiAffinityClassNames.SequenceEqual(new[] { "fs" }), "anti-affinity class names");
Assert(data.Resources!.Select(r => r.Type).SequenceEqual(new[] { "File Server", "Network Name" }), "the role's resource types (by name)");
var home = roles.Single(r => r.Name == "FS-HOME");
Assert(home is { AutoFailback: false, FailbackWindowStart: -1 } && home.PreferredOwners!.SequenceEqual(new[] { "FSN1" }),
    "failback prevented, no window, one preferred owner");
Assert(home.Resources!.Single().StateName == "Failed", "a failed resource");
Assert(data.Resources!.All(r => r.PossibleOwners!.SequenceEqual(new[] { "FSN1", "FSN2" })) && home.Resources!.Single().PossibleOwners!.SequenceEqual(new[] { "FSN1" })
    && fs.Parts["roles"].Notes == null, "possible owners per resource (MSCluster_ResourceToPossibleOwner)");
var noPossible = ClusterInventory.Build(fileServer with { PossibleOwners = WmiRows.Failed("Access denied") });
Assert(((List<ClusterRoleItem>)noPossible.Parts["roles"].Items!).All(g => g.Resources!.All(r => r.PossibleOwners == null))
    && noPossible.Parts["roles"].Notes!.Single() == "possible owners unknown: Access denied",
    "possible owners not read: null (unknown, a failback stops), with the reason");
Assert(roles.Last().Name == "Cluster Group" && roles.Last().IsCore, "core groups last, marked");
var fsJson = JsonSerializer.Serialize(new ClusterReport { Member = true, State = "member", Name = "FSCLU", Inventory = fs }, json);
Assert(fsJson.Contains("\"inventory\":{\"id\":\"6f1c2a10") && fsJson.Contains("\"preferredOwners\":[\"FSN1\",\"FSN2\"]")
       && fsJson.Contains("\"autoFailback\":true") && fsJson.Contains("\"failbackWindowStart\":22"), "JSON: camelCase in cluster.inventory");
Assert(!JsonSerializer.Serialize(new ClusterReport(), json).Contains("inventory"), "no inventory: left out of the JSON");

// === 2: a 3-node S2D cluster, one node's disks in maintenance, a repair job running ===
var s2dNodes = new[] { "S2N1", "S2N2", "S2N3" };
var disks = new List<IReadOnlyDictionary<string, object?>>();
var links = new List<IReadOnlyDictionary<string, object?>>();
var storageNodes = s2dNodes.Select((n, i) => (IReadOnlyDictionary<string, object?>)Row(("ObjectId", $"SN{i}"), ("Name", $"{n}.example.test"))).ToList();
string StorageNodePath(int i) => $"\\\\S2N1\\ROOT\\Microsoft\\Windows\\Storage:MSFT_StorageNode.ObjectId=\"SN{i}\"";
for (var n = 0; n < 3; n++)
    for (var d = 0; d < 4; d++)
    {
        var id = $"{{1}}\\\\S2N1\\root/Microsoft/Windows/Storage/Providers_v2\\SPACES_PhysicalDisk.ObjectId=\"{{aa}}:PD:{{{n}{d}}}\"";
        var maintenance = n == 2;
        disks.Add(Row(("ObjectId", id), ("FriendlyName", $"Disk {n}{d}"), ("SerialNumber", $"SN-{n}{d}"),
            // the raw read of the lab (2026-12-20, a drained node): HealthStatus 1, OperationalStatus [53270]; the others 0, [2]
            ("HealthStatus", (ushort)(maintenance ? 1 : 0)), ("OperationalStatus", maintenance ? new ushort[] { 53270 } : new ushort[] { 2 }),
            ("Usage", (ushort)1), ("MediaType", (ushort)4), ("CannotPoolReason", new ushort[] { 2 })));
        var escaped = id.Replace("\\", "\\\\").Replace("\"", "\\\"");
        for (var k = 0; k < 3; k++)  // every disk is linked to every node; physically connected to one
            links.Add(Row(("StorageNode", StorageNodePath(k)),
                ("PhysicalDisk", $"\\\\S2N1\\ROOT\\Microsoft\\Windows\\Storage:MSFT_PhysicalDisk.ObjectId=\"{escaped}\""),
                ("IsPhysicallyConnected", k == n)));
    }
disks.Add(Row(("ObjectId", "boot"), ("FriendlyName", "Boot disk"), ("HealthStatus", (ushort)0), ("OperationalStatus", new ushort[] { 2 }),
    ("CannotPoolReason", new ushort[] { 7 })));
var s2d = new ClusterInventoryInput
{
    ReadAt = readAt,
    Cluster = WmiRows.Of(Row(("Name", "S2DCLU"), ("S2DEnabled", 1u))),
    RegistryClusterId = "0b7d4b1e-2222-4c3c-8d4e-1f2e3d4c5b6a",
    Nodes = WmiRows.Of(s2dNodes.Select(n => (IReadOnlyDictionary<string, object?>)Row(("Name", n), ("State", n == "S2N3" ? 2u : 0u))).ToArray()),
    Groups = WmiRows.Of(Row(("Name", "VM01"), ("GroupType", 111u), ("State", 0u), ("OwnerNode", "S2N1"))),
    PreferredOwners = WmiRows.Of(),
    PossibleOwners = WmiRows.Of(),
    Resources = WmiRows.Of(Row(("Name", "Cluster Virtual Disk (Volume1)"), ("Type", "Physical Disk"), ("State", 2u), ("OwnerNode", "S2N2"), ("IsClusterSharedVolume", true))),
    GroupResources = WmiRows.Of(),
    Csvs = WmiRows.Of(Row(("Name", "Cluster Virtual Disk (Volume1)"), ("VolumeName", "\\\\?\\Volume{1}\\"), ("FaultState", 0u), ("BackupState", 0u))),
    Pools = WmiRows.Of(Row(("FriendlyName", "Primordial"), ("IsPrimordial", true), ("HealthStatus", (ushort)0), ("OperationalStatus", new ushort[] { 2 })),
                       Row(("FriendlyName", "S2D on S2DCLU"), ("IsPrimordial", false), ("HealthStatus", (ushort)1),
                           ("OperationalStatus", new ushort[] { 3 }), ("IsReadOnly", false), ("Size", 48_000_000_000_000UL), ("AllocatedSize", 20_000_000_000_000UL))),
    VirtualDisks = WmiRows.Of(Row(("FriendlyName", "Volume1"), ("HealthStatus", (ushort)1), ("OperationalStatus", new ushort[] { 3, 0xD003 }),
        ("ResiliencySettingName", "Mirror"), ("Size", 4_000_000_000_000UL), ("FootprintOnPool", 12_000_000_000_000UL))),
    PhysicalDisks = new WmiRows(disks, null, 812),
    StorageNodes = new WmiRows(storageNodes, null, 40),
    NodeDisks = new WmiRows(links, null, 950),
    Jobs = WmiRows.Of(Row(("Name", "Volume1-Repair"), ("JobState", (ushort)4), ("PercentComplete", (ushort)45), ("BytesProcessed", 100UL), ("BytesTotal", 220UL)),
                      Row(("Name", "Volume1-Rebalance"), ("JobState", (ushort)7), ("PercentComplete", (ushort)100))),
    StatusNames = new Dictionary<string, IReadOnlyDictionary<int, string>>
    {
        ["MSFT_PhysicalDisk.OperationalStatus"] = new Dictionary<int, string> { [2] = "OK", [0xD016] = "In Maintenance Mode" },
    },
};
var sd = ClusterInventory.Build(s2d);
Assert(sd.Id == "0b7d4b1e-2222-4c3c-8d4e-1f2e3d4c5b6a" && sd.IdSource == "registry", "no Id in WMI: the registry's ClusterInstanceID");
Assert(sd.S2d == true && sd.Parts.Count == 7, "S2D: 3 cluster parts and 4 storage parts");
var pools = (List<StoragePoolItem>)sd.Parts["pools"].Items!;
Assert(pools.Count == 1 && pools[0] is { Name: "S2D on S2DCLU", HealthName: "Warning", Size: 48_000_000_000_000 }
       && pools[0].OperationalStatus.SequenceEqual(new[] { "Degraded" }), "the non-primordial pool: Warning, Degraded");
var vd = ((List<VirtualDiskItem>)sd.Parts["virtualDisks"].Items!).Single();
Assert(vd.OperationalStatus.SequenceEqual(new[] { "Degraded", "Incomplete" }) && vd.Resiliency == "Mirror", "virtual disk: Degraded, Incomplete (0xD003), mirror");
var perNode = (List<StorageNodeDisks>)sd.Parts["disks"].Items!;
Assert(perNode.Select(g => g.Name).SequenceEqual(new string?[] { "S2N1", "S2N2", "S2N3" }), "disks per storage node (short names), the boot disk left out");
Assert(perNode.All(g => g.Total == 4), "4 pool disks per node (physically connected, not every linked node)");
Assert(perNode[2] is { Maintenance: 4, Warning: 4 } && perNode[0] is { Maintenance: 0, Healthy: 4 }, "S2N3's 4 disks in maintenance mode");
Assert(perNode.All(g => g.Disks.Count == 4) && perNode[0].Disks.All(d => d.Ok) && perNode[2].Disks.All(d => !d.Ok),
    "every disk listed; Ok only when Healthy, OK and not in maintenance");
Assert(perNode[2].Disks[0].OperationalStatus.SequenceEqual(new[] { "In Maintenance Mode" }), "the machine's own status name for 0xD016");
Assert(sd.Parts["disks"].Ms == 812 + 40 + 950 && sd.Parts["disks"].Notes == null, "the query time per part: its side queries included");
var jobs = (List<StorageJobItem>)sd.Parts["jobs"].Items!;
Assert(jobs.Count == 1 && jobs[0] is { Name: "Volume1-Repair", StateName: "Running", Running: true, Percent: 45, BytesTotal: 220 },
    "the running repair job at 45 %; the completed one left out");
var csv = ((List<ClusterCsvItem>)sd.Parts["csvs"].Items!).Single();
Assert(csv is { OwnerNode: "S2N2", StateName: "Online", FaultStateName: "No faults" }, "CSV with its owner node from its resource");
Assert(((List<ClusterRoleItem>)sd.Parts["roles"].Items!).Single() is { TypeName: "Virtual machine", PreferredOwners.Count: 0 },
    "a VM role without preferred owners: an empty list, not unknown");

// without the class definition's names: the code shown as hex, and still counted as maintenance - decisions go by the
// codes (0xD01C starting, 0xD016 in, 0xD01D stopping), never by names, which a machine may give in its own language
var noNames = ClusterInventory.Build(s2d with { StatusNames = null });
var group3 = ((List<StorageNodeDisks>)noNames.Parts["disks"].Items!)[2];
Assert(group3.Disks[0].OperationalStatus.SequenceEqual(new[] { "In Maintenance Mode" }) && group3.Maintenance == 4 && group3.InMaintenance == 4,
    "without the class definition: the name from Windows' table read on the lab, counted as maintenance by its code");
var localized = ClusterInventory.Build(s2d with { StatusNames = new Dictionary<string, IReadOnlyDictionary<int, string>>
{
    ["MSFT_PhysicalDisk.OperationalStatus"] = new Dictionary<int, string> { [2] = "OK", [0xD016] = "Im Wartungsmodus" },
} });
Assert(((List<StorageNodeDisks>)localized.Parts["disks"].Items!)[2] is { Maintenance: 4, InMaintenance: 4 }
       && ((List<StorageNodeDisks>)localized.Parts["disks"].Items!)[0].Disks.All(d => d.Ok),
    "a German status name changes nothing: maintenance and OK by the codes");
var withDetails = disks.Select(d => (IReadOnlyDictionary<string, object?>)new Dictionary<string, object?>(d, StringComparer.OrdinalIgnoreCase)).ToList();
((Dictionary<string, object?>)withDetails[0])["OperationalDetails"] = new[] { "In Maintenance Mode" };
var details = ClusterInventory.Build(s2d with { StatusNames = null, PhysicalDisks = new WmiRows(withDetails, null, 1) });
Assert(((List<StorageNodeDisks>)details.Parts["disks"].Items!)[0].Maintenance == 0, "OperationalDetails text decides nothing");
var starting = disks.Select(d => (IReadOnlyDictionary<string, object?>)new Dictionary<string, object?>(d, StringComparer.OrdinalIgnoreCase)).ToList();
foreach (var i in new[] { 8, 9 })
    ((Dictionary<string, object?>)starting[i])["OperationalStatus"] = new ushort[] { 0xD01C };
// round 8's wrong constants: 0xD011/0xD012/0xD013 are no MSFT_PhysicalDisk status (they are MSFT_Disk's Not Ready, No
// Media, Offline) - a disk reporting them is not in maintenance, and not OK either
var wrongCodes = disks.Select(d => (IReadOnlyDictionary<string, object?>)new Dictionary<string, object?>(d, StringComparer.OrdinalIgnoreCase)).ToList();
foreach (var (i, code) in new[] { (8, (ushort)0xD011), (9, (ushort)0xD012), (10, (ushort)0xD013) })
    ((Dictionary<string, object?>)wrongCodes[i])["OperationalStatus"] = new[] { code };
var wrongGroup = ((List<StorageNodeDisks>)ClusterInventory.Build(s2d with { PhysicalDisks = new WmiRows(wrongCodes, null, 1) }).Parts["disks"].Items!)[2];
Assert(wrongGroup is { Maintenance: 1, InMaintenance: 1 } && wrongGroup.Disks.Count(d => d.Ok) == 0,
    "0xD011/0xD012/0xD013 are not maintenance (only the fourth disk, 53270, is)");
var half = ((List<StorageNodeDisks>)ClusterInventory.Build(s2d with { PhysicalDisks = new WmiRows(starting, null, 1) }).Parts["disks"].Items!)[2];
Assert(half is { Maintenance: 4, InMaintenance: 2 }, "two disks still starting maintenance: in maintenance for 'none', not for 'all'");

// disks per node unknown (association failed): one group without a node and a note
var noLinks = ClusterInventory.Build(s2d with { NodeDisks = WmiRows.Failed("Access denied") });
var single = ((List<StorageNodeDisks>)noLinks.Parts["disks"].Items!).Single();
Assert(single is { Name: null, Total: 12, Maintenance: 4 } && noLinks.Parts["disks"].Notes!.Single().Contains("Access denied"),
    "node per disk unknown: one group without a node, with the reason");

// === 3: a query timing out -> unknown, never healthy ===
var timedOut = ClusterInventory.Build(s2d with
{
    Nodes = WmiRows.Failed("timed out after 20 s", 20000),
    Pools = WmiRows.Failed("timed out after 20 s", 20000),
    PreferredOwners = WmiRows.Failed("ManagementException: Generic failure"),
    Jobs = WmiRows.Failed("not read: the cluster inventory's time budget (90 s) was used up"),
});
Assert(timedOut.Parts["nodes"] is { Ok: false, Error: "timed out after 20 s", Ms: 20000, Items: null }, "nodes timed out: unknown with the reason");
Assert(timedOut.Parts["pools"] is { Ok: false, Items: null } && timedOut.Parts["virtualDisks"].Ok, "pool timed out: unknown; the virtual disks still read");
Assert(timedOut.Parts["jobs"].Error!.Contains("budget"), "budget used up: the reason");
var r3 = (List<ClusterRoleItem>)timedOut.Parts["roles"].Items!;
Assert(timedOut.Parts["roles"].Ok && r3.Single().PreferredOwners == null
       && timedOut.Parts["roles"].Notes!.Single() == "preferred owners unknown: ManagementException: Generic failure",
    "preferred owners failed: the roles are read, their preferred owners unknown (null, not empty)");
var timedJson = JsonSerializer.Serialize(timedOut, json);
Assert(timedJson.Contains("\"nodes\":{\"ok\":false,\"error\":\"timed out after 20 s\"") && timedJson.Contains("\"preferredOwners\":null"),
    "JSON: ok false with the error; preferredOwners null");
var noCluster = ClusterInventory.Build(new ClusterInventoryInput { ReadAt = readAt });
Assert(noCluster.Id == null && noCluster.Name == null && noCluster.Parts.Values.All(p => !p.Ok), "nothing read: every part unknown, no Id");
Assert(ClusterInventory.Build(fileServer with { Cluster = WmiRows.Of(Row(("Name", "X"), ("Id", "not-a-guid"))) }).Id == null, "an Id that is no GUID: none");

// === 4: fixes after the first real test (fixtures: a 3-node S2D cluster "cluster-1", nodes node-a/b/c) ===
string StoragePath(string cls, string objectId) =>
    $"\\\\NODE-A\\ROOT\\Microsoft\\Windows\\Storage:{cls}.ObjectId=\"{Esc(objectId)}\"";
string RelOf(string cls, string objectId) => $"{cls}.ObjectId=\"{Esc(objectId)}\"";
var cNodes = new[] { "node-a", "node-b", "node-c" };

// CSV: its Name is the mount path; owner and state come from its resource by MSCluster_ClusterSharedVolumeToResource
var csvInput = s2d with
{
    Resources = WmiRows.Of(Row(("Name", "Cluster Virtual Disk (Volume1)"), ("Type", "Physical Disk"), ("State", 2u), ("OwnerNode", "node-b"),
        ("IsClusterSharedVolume", true))),
    Csvs = WmiRows.Of(Row(("__RELPATH", "MSCluster_ClusterSharedVolume.Name=\"C:\\\\ClusterStorage\\\\Volume1\""),
        ("Name", "C:\\ClusterStorage\\Volume1"), ("VolumeName", "\\\\?\\Volume{1}\\"), ("FaultState", 0u), ("BackupState", 0u))),
    CsvResources = WmiRows.Of(Row(
        ("GroupComponent", "\\\\NODE-A\\root\\MSCluster:MSCluster_ClusterSharedVolume.Name=\"C:\\\\ClusterStorage\\\\Volume1\""),
        ("PartComponent", "\\\\NODE-A\\root\\MSCluster:MSCluster_Resource.Name=\"Cluster Virtual Disk (Volume1)\""))),
};
var csv4 = ((List<ClusterCsvItem>)ClusterInventory.Build(csvInput).Parts["csvs"].Items!).Single();
Assert(csv4 is { Name: "C:\\ClusterStorage\\Volume1", OwnerNode: "node-b", StateName: "Online", Resource: "Cluster Virtual Disk (Volume1)" },
    "CSV by its path: owner node and Online from its resource (the association), not Unknown");
var csvNoLink = ClusterInventory.Build(csvInput with { CsvResources = WmiRows.Failed("Invalid class") });
var csv5 = ((List<ClusterCsvItem>)csvNoLink.Parts["csvs"].Items!).Single();
Assert(csv5 is { OwnerNode: null, StateName: "Unknown" } && csvNoLink.Parts["csvs"].Notes!.Single().Contains("Invalid class"),
    "association not readable: owner and state unknown, with a note saying why");
Assert(ClusterInventory.RelPath("\\\\H\\root\\ns:C.K=\"a:b\"") == "C.K=\"a:b\"" && ClusterInventory.RelPath("C.K=\"x\"") == "C.K=\"x\"",
    "RelPath: server and namespace removed, a colon inside the key kept");

// disks per node: the association's references match the disks' own paths (__RELPATH), whatever the reference
// properties are called and even when the ObjectId inside the reference names another host
var d4 = new List<IReadOnlyDictionary<string, object?>>();
var l4 = new List<IReadOnlyDictionary<string, object?>>();
var sn4 = cNodes.Select((n, i) => (IReadOnlyDictionary<string, object?>)Row(("__RELPATH", RelOf("MSFT_StorageNode", $"{{sn}}:{i}")),
    ("ObjectId", $"{{sn}}:{i}"), ("Name", $"{n}.example.test"))).ToList();
for (var n = 0; n < 3; n++)
    for (var d = 0; d < 4; d++)
    {
        var objectId = $"{{1}}\\\\node-a\\root/Microsoft/Windows/Storage/Providers_v2\\SPACES_PhysicalDisk.ObjectId=\"{{c1}}:PD:{{{n}{d}}}\"";
        var bad = n == 1 && d == 3;
        d4.Add(Row(("__RELPATH", RelOf("MSFT_PhysicalDisk", objectId)), ("ObjectId", objectId.Replace("node-a", "cluster-1")),
            ("FriendlyName", $"Disk {n}{d}"), ("SerialNumber", $"SER-{n}{d}"), ("HealthStatus", (ushort)(bad ? 2 : 0)),
            ("OperationalStatus", bad ? new ushort[] { 13 } : new ushort[] { 2 }), ("Usage", (ushort)(d == 0 ? 5 : 1)),
            ("MediaType", (ushort)(d == 0 ? 4 : 3)), ("BusType", (ushort)(d == 0 ? 17 : 10)), ("Size", 4_000_000_000_000UL),
            ("EnclosureNumber", (ushort)(n + 1)), ("SlotNumber", (ushort)d), ("CannotPoolReason", new ushort[] { 2 })));
        for (var k = 0; k < 3; k++)
            l4.Add(Row(("Antecedent", StoragePath("MSFT_StorageNode", $"{{sn}}:{k}")), ("Dependent", StoragePath("MSFT_PhysicalDisk", objectId)),
                ("IsPhysicallyConnected", k == n)));
    }
var diskInput = s2d with { PhysicalDisks = new WmiRows(d4, null, 30), StorageNodes = new WmiRows(sn4, null, 5), NodeDisks = new WmiRows(l4, null, 20) };
var g4 = (List<StorageNodeDisks>)ClusterInventory.Build(diskInput).Parts["disks"].Items!;
Assert(g4.Select(g => g.Name).SequenceEqual(new string?[] { "node-a", "node-b", "node-c" }) && g4.All(g => g.Total == 4),
    "3 nodes, 4 disks each (by path), no 'node unknown' row");
Assert(g4[1].Disks[0] is { Name: "Disk 13", HealthName: "Unhealthy", Ok: false } && g4[1].Disks[0].OperationalStatus.SequenceEqual(new[] { "Lost Communication" })
       && g4[1].Disks.Skip(1).All(d => d.Ok), "a node's disks: the unhealthy one (Lost Communication) first");
Assert(g4[0].Disks.Single(d => d.Name == "Disk 00") is { Usage: "Journal", MediaType: "SSD", Bus: "NVMe", Size: 4_000_000_000_000, Enclosure: 1, Slot: 0, Serial: "SER-00" },
    "a disk's usage (Journal), media, bus, size, enclosure and slot");
Assert(g4[2].Disks.Single(d => d.Name == "Disk 21") is { Usage: "Auto-Select", Bus: "SAS", MediaType: "HDD" }, "Auto-Select, SAS, HDD");
var m4 = ClusterInventory.MatchDiskNodes(diskInput.PhysicalDisks!, diskInput.StorageNodes!, diskInput.NodeDisks!);
Assert(m4 == new ClusterInventory.DiskNodeMatch(12, 12, 36, 36), "match: 12 of 12 disks, 36 links all with IsPhysicallyConnected");
var usageNames = ClusterInventory.Build(diskInput with { StatusNames = new Dictionary<string, IReadOnlyDictionary<int, string>>
    { ["MSFT_PhysicalDisk.Usage"] = new Dictionary<int, string> { [4] = "Retired", [5] = "Journal (own)" } } });
Assert(((List<StorageNodeDisks>)usageNames.Parts["disks"].Items!)[0].Disks.Single(d => d.Name == "Disk 00").Usage == "Journal (own)",
    "usage named by the machine's own class definition first");

// the enumeration gives no links (what the first real S2D cluster showed): one group without a node, a note with the counts
var emptyLinks = ClusterInventory.Build(diskInput with { NodeDisks = new WmiRows(new List<IReadOnlyDictionary<string, object?>>(), null, 3) });
Assert(((List<StorageNodeDisks>)emptyLinks.Parts["disks"].Items!).Single() is { Name: null, Total: 12 }
       && emptyLinks.Parts["disks"].Notes!.Single() == "disks per node unknown for 12 of 12 disks: 0 disk-node links read, 0 with IsPhysicallyConnected",
    "no links: node unknown, with what was read");
Assert(ClusterInventory.MatchDiskNodes(diskInput.PhysicalDisks!, diskInput.StorageNodes!, WmiRows.Of()).Matched == 0,
    "no links: 0 matched (the probe then reads per storage node)");
// links per node (REFERENCES OF): every node's links, flagged
var perNodeLinks = ClusterInventory.Build(diskInput with { NodeDisksSource = "per storage node" });
Assert(perNodeLinks.Parts["disks"].Notes == null, "per storage node links: all matched, no note");
// the class has no IsPhysicallyConnected: a disk linked to every node stays without a node (never guessed)
var noFlag = l4.Select(r => (IReadOnlyDictionary<string, object?>)r.Where(kv => kv.Key != "IsPhysicallyConnected")
    .ToDictionary(kv => kv.Key, kv => kv.Value, StringComparer.OrdinalIgnoreCase)).ToList();
var unflagged = ClusterInventory.Build(diskInput with { NodeDisks = new WmiRows(noFlag, null, 1) });
Assert(((List<StorageNodeDisks>)unflagged.Parts["disks"].Items!).Single().Name == null
       && unflagged.Parts["disks"].Notes!.Single().EndsWith("36 disk-node links read, 0 with IsPhysicallyConnected"),
    "no IsPhysicallyConnected and every disk on every node: node unknown, not guessed");
// a disk listed twice by the provider (same ObjectId) is counted once
var twice = ClusterInventory.Build(diskInput with { PhysicalDisks = new WmiRows(d4.Concat(new[] { d4[0] }).ToList(), null, 1) });
Assert(((List<StorageNodeDisks>)twice.Parts["disks"].Items!).Sum(g => g.Total) == 12, "a disk listed twice: counted once");

// group types: 123/124 named from CLUSGROUP_TYPE; an undocumented value stays Unknown (n)
var typed = ClusterInventory.Build(fileServer with
{
    Groups = WmiRows.Of(Row(("Name", "SDDC Group"), ("GroupType", 123u), ("IsCore", true), ("State", 0u)),
        Row(("Name", "User Manager Group"), ("GroupType", 124u), ("State", 0u)),
        Row(("Name", "role-x"), ("GroupType", 130u), ("State", 0u))),
});
var tr = (List<ClusterRoleItem>)typed.Parts["roles"].Items!;
Assert(tr.Single(r => r.Name == "SDDC Group").TypeName == "Core SDDC" && tr.Single(r => r.Name == "User Manager Group").TypeName == "User manager"
       && tr.Single(r => r.Name == "role-x").TypeName == "Unknown (130)", "types 123 Core SDDC, 124 User manager; 130 Unknown (130)");

// a role's disk resources with their size: resource -> disk -> partitions (TotalSize in MB)
string ClusterPath(string cls, string key, string value) => $"\\\\NODE-A\\root\\MSCluster:{cls}.{key}=\"{Esc(value)}\"";
var roleDisks = ClusterInventory.Build(fileServer with
{
    Groups = WmiRows.Of(Row(("Name", "fs-1"), ("GroupType", 100u), ("State", 0u), ("OwnerNode", "node-a"))),
    Resources = WmiRows.Of(Row(("Name", "Cluster Disk 2"), ("Type", "Physical Disk"), ("State", 2u)),
        Row(("Name", "fs-1"), ("Type", "Network Name"), ("State", 2u))),
    GroupResources = WmiRows.Of(Row(("GroupComponent", GroupPath("fs-1")), ("PartComponent", ResourcePath("Cluster Disk 2"))),
        Row(("GroupComponent", GroupPath("fs-1")), ("PartComponent", ResourcePath("fs-1")))),
    ResourceDisks = WmiRows.Of(Row(("GroupComponent", ClusterPath("MSCluster_Resource", "Name", "Cluster Disk 2")),
        ("PartComponent", ClusterPath("MSCluster_Disk", "Id", "{d2}")))),
    DiskPartitionLinks = WmiRows.Of(
        Row(("GroupComponent", ClusterPath("MSCluster_Disk", "Id", "{d2}")), ("PartComponent", ClusterPath("MSCluster_DiskPartition", "Path", "\\\\?\\p1"))),
        Row(("GroupComponent", ClusterPath("MSCluster_Disk", "Id", "{d2}")), ("PartComponent", ClusterPath("MSCluster_DiskPartition", "Path", "\\\\?\\p2")))),
    DiskPartitions = WmiRows.Of(Row(("__RELPATH", "MSCluster_DiskPartition.Path=\"\\\\\\\\?\\\\p1\""), ("Path", "\\\\?\\p1"), ("TotalSize", 102400u)),
        Row(("Path", "\\\\?\\p2"), ("TotalSize", 512u))),
});
var rr = ((List<ClusterRoleItem>)roleDisks.Parts["roles"].Items!).Single().Resources!;
Assert(rr.Single(r => r.Name == "Cluster Disk 2").Size == (102400L + 512) * 1024 * 1024 && rr.Single(r => r.Name == "fs-1").Size == null,
    "the role's disk resource with its size (two partitions); other resources without one");
var noSizes = ClusterInventory.Build(fileServer with { ResourceDisks = WmiRows.Failed("Invalid class") });
Assert(((List<ClusterRoleItem>)noSizes.Parts["roles"].Items!).All(r => r.Resources!.All(x => x.Size == null)) && noSizes.Parts["roles"].Notes == null,
    "sizes not readable: null, the roles still read");

// === client access points: the cluster's and a role's network name and IP addresses (private properties) ===
Dictionary<string, object?> Priv(params (string Key, object? Value)[] values) => Row(values);
var access = ClusterInventory.Build(fileServer with
{
    Groups = WmiRows.Of(Row(("Name", "Cluster Group"), ("GroupType", 1u), ("IsCore", true), ("State", 0u)),
        Row(("Name", "fs-2"), ("GroupType", 100u), ("State", 0u)),
        Row(("Name", "vm-7"), ("GroupType", 111u), ("State", 0u))),
    Resources = WmiRows.Of(
        Row(("Name", "Cluster Name"), ("Type", "Network Name"), ("State", 2u), ("PrivateProperties", Priv(("Name", "GCLU"), ("DnsName", "gclu")))),
        Row(("Name", "Cluster IP Address"), ("Type", "IP Address"), ("State", 2u),
            ("PrivateProperties", Priv(("Address", "10.20.0.10"), ("SubnetMask", "255.255.255.0"), ("EnableDhcp", 0u)))),
        Row(("Name", "Cluster IP Address fd00::10"), ("Type", "IPv6 Address"), ("State", 2u),
            ("PrivateProperties", Priv(("Address", "fd00::10"), ("PrefixLength", 64u)))),
        Row(("Name", "fs-2"), ("Type", "Network Name"), ("State", 2u), ("PrivateProperties", Priv(("Name", "FS-2")))),
        Row(("Name", "IP Address 10.20.0.31"), ("Type", "IP Address"), ("State", 2u),
            ("PrivateProperties", Priv(("Address", "10.20.0.31"), ("SubnetMask", "255.255.252.0"), ("EnableDhcp", 1u)))),
        Row(("Name", "Virtual Machine vm-7"), ("Type", "Virtual Machine"), ("State", 2u), ("PrivateProperties", Priv()))),
    GroupResources = WmiRows.Of(
        Row(("GroupComponent", GroupPath("Cluster Group")), ("PartComponent", ResourcePath("Cluster Name"))),
        Row(("GroupComponent", GroupPath("Cluster Group")), ("PartComponent", ResourcePath("Cluster IP Address"))),
        Row(("GroupComponent", GroupPath("Cluster Group")), ("PartComponent", ResourcePath("Cluster IP Address fd00::10"))),
        Row(("GroupComponent", GroupPath("fs-2")), ("PartComponent", ResourcePath("fs-2"))),
        Row(("GroupComponent", GroupPath("fs-2")), ("PartComponent", ResourcePath("IP Address 10.20.0.31"))),
        Row(("GroupComponent", GroupPath("vm-7")), ("PartComponent", ResourcePath("Virtual Machine vm-7")))),
});
var ar = (List<ClusterRoleItem>)access.Parts["roles"].Items!;
var core = ar.Single(r => r.Name == "Cluster Group").Resources!;
Assert(core.Single(x => x.Name == "Cluster Name").DnsName == "gclu", "the cluster's network name: DnsName");
Assert(core.Single(x => x.Name == "Cluster IP Address") is { Address: "10.20.0.10", PrefixLength: 24, SubnetMask: "255.255.255.0", Dhcp: false, Ipv6: false },
    "the cluster's IPv4 address with its mask as prefix length, static");
Assert(core.Single(x => x.Name == "Cluster IP Address fd00::10") is { Address: "fd00::10", PrefixLength: 64, Ipv6: true, Dhcp: null, SubnetMask: null },
    "the cluster's IPv6 address with its PrefixLength");
var fs2 = ar.Single(r => r.Name == "fs-2").Resources!;
Assert(fs2.Single(x => x.Name == "fs-2").DnsName == "FS-2" && fs2.Single(x => x.Type == "IP Address") is { Address: "10.20.0.31", PrefixLength: 22, Dhcp: true },
    "a role's client access point: network name (Name without DnsName), DHCP address /22");
Assert(ar.Single(r => r.Name == "vm-7").Resources!.All(x => x.Address == null && x.DnsName == null), "a VM role: no access point");
Assert(ClusterInventory.MaskBits("255.255.255.255") == 32 && ClusterInventory.MaskBits("0.0.0.0") == 0
       && ClusterInventory.MaskBits("255.0.255.0") == null && ClusterInventory.MaskBits("fd00::") == null && ClusterInventory.MaskBits(null) == null,
    "mask bits: /32, /0; not contiguous or not IPv4: null");
var noPriv = ClusterInventory.Build(fileServer);
Assert(((List<ClusterRoleItem>)noPriv.Parts["roles"].Items!).SelectMany(r => r.Resources!).All(x => x.Address == null && x.DnsName == null),
    "no private properties (an older reading): no addresses, nothing guessed");
var accessJson = JsonSerializer.Serialize(core.Single(x => x.Name == "Cluster IP Address"), json);
Assert(accessJson.Contains("\"address\":\"10.20.0.10\"") && accessJson.Contains("\"prefixLength\":24") && accessJson.Contains("\"dhcp\":false"),
    "JSON: address, prefixLength, dhcp (camelCase)");

// === the disk behind a role's disk resource: a shared VHDX is "Msft Virtual Disk" ===
var shared = ClusterInventory.Build(fileServer with
{
    Groups = WmiRows.Of(Row(("Name", "fs-3"), ("GroupType", 100u), ("State", 0u))),
    Resources = WmiRows.Of(Row(("Name", "Cluster Disk 1"), ("Type", "Physical Disk"), ("State", 2u)),
        Row(("Name", "Cluster Disk 2"), ("Type", "Physical Disk"), ("State", 2u)),
        Row(("Name", "Cluster Disk 3"), ("Type", "Physical Disk"), ("State", 2u))),
    GroupResources = WmiRows.Of(Row(("GroupComponent", GroupPath("fs-3")), ("PartComponent", ResourcePath("Cluster Disk 1"))),
        Row(("GroupComponent", GroupPath("fs-3")), ("PartComponent", ResourcePath("Cluster Disk 2"))),
        Row(("GroupComponent", GroupPath("fs-3")), ("PartComponent", ResourcePath("Cluster Disk 3")))),
    ResourceDisks = WmiRows.Of(
        Row(("GroupComponent", ClusterPath("MSCluster_Resource", "Name", "Cluster Disk 1")), ("PartComponent", ClusterPath("MSCluster_Disk", "Id", "{c1}"))),
        Row(("GroupComponent", ClusterPath("MSCluster_Resource", "Name", "Cluster Disk 2")), ("PartComponent", ClusterPath("MSCluster_Disk", "Id", "{c2}"))),
        Row(("GroupComponent", ClusterPath("MSCluster_Resource", "Name", "Cluster Disk 3")), ("PartComponent", ClusterPath("MSCluster_Disk", "Id", "{c3}")))),
    DiskPartitionLinks = WmiRows.Of(),
    DiskPartitions = WmiRows.Of(),
    ClusterDisks = WmiRows.Of(Row(("Id", "{c1}"), ("UniqueId", "60022480AAAA"), ("GptGuid", "{11111111-0000-4000-8000-000000000001}")),
        Row(("Id", "{c2}"), ("GptGuid", "{22222222-0000-4000-8000-000000000002}")),
        Row(("Id", "{c3}"), ("Signature", 12345u))),
    LocalDisks = WmiRows.Of(
        Row(("UniqueId", "60022480AAAA"), ("FriendlyName", "Msft Virtual Disk"), ("Manufacturer", "Msft"), ("Model", "Virtual Disk")),
        Row(("Guid", "22222222-0000-4000-8000-000000000002"), ("Manufacturer", "ACME"), ("Model", "SAN LUN")),
        Row(("UniqueId", "OTHER"), ("Signature", 999u), ("FriendlyName", "Msft Virtual Disk"))),
});
var sr = ((List<ClusterRoleItem>)shared.Parts["roles"].Items!).Single().Resources!;
Assert(sr.Single(x => x.Name == "Cluster Disk 1") is { Model: "Msft Virtual Disk", VirtualDisk: true }, "a disk by its UniqueId: Msft Virtual Disk, a virtual disk");
Assert(sr.Single(x => x.Name == "Cluster Disk 2") is { Model: "ACME SAN LUN", VirtualDisk: false }, "a disk by its GPT Guid: a SAN LUN, not virtual");
Assert(sr.Single(x => x.Name == "Cluster Disk 3") is { Model: null, VirtualDisk: null }, "a disk not found on this node: model unknown, nothing guessed");
Assert(shared.Parts["roles"].Notes == null, "models read: no note");
var noModels = ClusterInventory.Build(fileServer with { LocalDisks = WmiRows.Failed("Invalid namespace"), ClusterDisks = WmiRows.Of() });
Assert(noModels.Parts["roles"].Ok && noModels.Parts["roles"].Notes!.Single() == "disk models unknown: Invalid namespace",
    "MSFT_Disk not readable: the roles still read, a note says why");

// === cost: a large cluster (16 nodes, 500 roles, 416 disks - S2D's most per pool - every disk listed) ===
var bigDisks = new List<IReadOnlyDictionary<string, object?>>();
var bigLinks = new List<IReadOnlyDictionary<string, object?>>();
var bigNodes = Enumerable.Range(0, 16).Select(i => (IReadOnlyDictionary<string, object?>)Row(("ObjectId", $"SN{i}"), ("Name", $"N{i}"))).ToList();
for (var i = 0; i < 416; i++)
{
    bigDisks.Add(Row(("ObjectId", $"D{i}"), ("FriendlyName", $"Disk {i}"), ("SerialNumber", $"S{i}"), ("HealthStatus", (ushort)0),
        ("OperationalStatus", new ushort[] { 2 }), ("CannotPoolReason", new ushort[] { 2 })));
    for (var k = 0; k < 16; k++)
        bigLinks.Add(Row(("StorageNode", $"MSFT_StorageNode.ObjectId=\"SN{k}\""), ("PhysicalDisk", $"MSFT_PhysicalDisk.ObjectId=\"D{i}\""),
            ("IsPhysicallyConnected", k == i % 16)));
}
var big = s2d with
{
    Nodes = WmiRows.Of(Enumerable.Range(0, 16).Select(i => (IReadOnlyDictionary<string, object?>)Row(("Name", $"N{i}"), ("State", 0u))).ToArray()),
    Groups = WmiRows.Of(Enumerable.Range(0, 500).Select(i => (IReadOnlyDictionary<string, object?>)Row(("Name", $"VM{i}"), ("GroupType", 111u), ("State", 0u), ("OwnerNode", $"N{i % 16}"))).ToArray()),
    PreferredOwners = WmiRows.Of(Enumerable.Range(0, 1000).Select(i => (IReadOnlyDictionary<string, object?>)Row(("GroupComponent", GroupPath($"VM{i / 2}")), ("PartComponent", NodePath($"N{i % 16}")))).ToArray()),
    PhysicalDisks = new WmiRows(bigDisks, null, 0), StorageNodes = new WmiRows(bigNodes, null, 0), NodeDisks = new WmiRows(bigLinks, null, 0),
};
// with every role's resources: a VM resource each (its private properties not kept), the cluster's name and two addresses,
// 32 CSV disks with their models
var bigRes = new List<IReadOnlyDictionary<string, object?>>
{
    Row(("Name", "Cluster Name"), ("Type", "Network Name"), ("State", 2u), ("PrivateProperties", Priv(("DnsName", "bigclu")))),
    Row(("Name", "Cluster IP Address"), ("Type", "IP Address"), ("State", 2u), ("PrivateProperties", Priv(("Address", "10.9.0.10"), ("SubnetMask", "255.255.0.0"), ("EnableDhcp", 0u)))),
    Row(("Name", "Cluster IPv6"), ("Type", "IPv6 Address"), ("State", 2u), ("PrivateProperties", Priv(("Address", "fd00::9"), ("PrefixLength", 64u)))),
};
var bigGr = new List<IReadOnlyDictionary<string, object?>>
{
    Row(("GroupComponent", GroupPath("VM0")), ("PartComponent", ResourcePath("Cluster Name"))),
    Row(("GroupComponent", GroupPath("VM0")), ("PartComponent", ResourcePath("Cluster IP Address"))),
    Row(("GroupComponent", GroupPath("VM0")), ("PartComponent", ResourcePath("Cluster IPv6"))),
};
for (var i = 0; i < 500; i++)
{
    bigRes.Add(Row(("Name", $"Virtual Machine VM{i}"), ("Type", "Virtual Machine"), ("State", 2u), ("PrivateProperties", Priv())));
    bigGr.Add(Row(("GroupComponent", GroupPath($"VM{i}")), ("PartComponent", ResourcePath($"Virtual Machine VM{i}"))));
}
var bigRd = new List<IReadOnlyDictionary<string, object?>>();
var bigCd = new List<IReadOnlyDictionary<string, object?>>();
var bigLd = new List<IReadOnlyDictionary<string, object?>>();
for (var i = 0; i < 32; i++)
{
    bigRes.Add(Row(("Name", $"Cluster Virtual Disk (V{i})"), ("Type", "Physical Disk"), ("State", 2u), ("PrivateProperties", Priv())));
    bigGr.Add(Row(("GroupComponent", GroupPath($"VM{i}")), ("PartComponent", ResourcePath($"Cluster Virtual Disk (V{i})"))));
    bigRd.Add(Row(("GroupComponent", ClusterPath("MSCluster_Resource", "Name", $"Cluster Virtual Disk (V{i})")), ("PartComponent", ClusterPath("MSCluster_Disk", "Id", $"{{v{i}}}"))));
    bigCd.Add(Row(("Id", $"{{v{i}}}"), ("UniqueId", $"U{i}")));
    bigLd.Add(Row(("UniqueId", $"U{i}"), ("FriendlyName", $"V{i}"), ("Manufacturer", "Msft"), ("Model", "Storage Space")));
}
big = big with
{
    Resources = new WmiRows(bigRes, null, 0), GroupResources = new WmiRows(bigGr, null, 0), ResourceDisks = new WmiRows(bigRd, null, 0),
    DiskPartitionLinks = WmiRows.Of(), DiskPartitions = WmiRows.Of(), ClusterDisks = new WmiRows(bigCd, null, 0), LocalDisks = new WmiRows(bigLd, null, 0),
};
ClusterInventory.Build(big);  // warm up
var cpu0 = Process.GetCurrentProcess().TotalProcessorTime;
var watch = Stopwatch.StartNew();
ClusterInventoryReport? bigReport = null;
for (var i = 0; i < 20; i++) bigReport = ClusterInventory.Build(big);
var perBuild = watch.Elapsed.TotalMilliseconds / 20;
var cpuPerBuild = (Process.GetCurrentProcess().TotalProcessorTime - cpu0).TotalMilliseconds / 20;
var bigJson = JsonSerializer.Serialize(new ClusterReport { Member = true, State = "member", Inventory = bigReport }, json);
Console.WriteLine($"COST  large cluster (16 nodes, 500 roles, 535 resources, 32 disk models, 416 disks, 6656 links): build {perBuild:0.0} ms, CPU {cpuPerBuild:0.0} ms, JSON {bigJson.Length / 1024} KB; " +
                  $"S2D 3-node fixture JSON {JsonSerializer.Serialize(sd, json).Length / 1024.0:0.0} KB");
Assert(((List<StorageNodeDisks>)bigReport!.Parts["disks"].Items!).All(g => g.Total == 26 && g.Disks.Count == 26), "large cluster: 26 disks per node, all listed");
var bigVm0 = ((List<ClusterRoleItem>)bigReport.Parts["roles"].Items!).Single(r => r.Name == "VM0").Resources!;
Assert(bigVm0.Single(x => x.Name == "Cluster IP Address").PrefixLength == 16 && bigVm0.Single(x => x.Name == "Cluster Virtual Disk (V0)") is { Model: "V0", VirtualDisk: false },
    "large cluster: addresses and disk models read (a storage space is not a virtual disk)");
Assert(perBuild < 500, $"large cluster built in under 0.5 s ({perBuild:0.0} ms)");

// C9-4, the lab hotfix's table (carried back, round 10): the storage codes pinned to Windows' own MSFT_PhysicalDisk
// ValueMap in decimal as a read prints them (read on Windows Server 2025, 2026-12-20) - the test data is that table, never
// the constant: a guessed 0xD012 stopped every S2D run after its drain. CodeTableChecks pins the same values by their hex
// ValueMap text; both must agree.
var windowsPhysicalDiskValueMap = new Dictionary<string, int> { ["OK"] = 2, ["Lost Communication"] = 13,
    ["In Maintenance Mode"] = 53270, ["Starting Maintenance Mode"] = 53276, ["Stopping Maintenance Mode"] = 53277 };
Assert(MsftPhysicalDisk.OperationalStatus.Ok == windowsPhysicalDiskValueMap["OK"]
    && MsftPhysicalDisk.OperationalStatus.LostCommunication == windowsPhysicalDiskValueMap["Lost Communication"]
    && MsftPhysicalDisk.OperationalStatus.InMaintenance == windowsPhysicalDiskValueMap["In Maintenance Mode"]
    && MsftPhysicalDisk.OperationalStatus.StartingMaintenance == windowsPhysicalDiskValueMap["Starting Maintenance Mode"]
    && MsftPhysicalDisk.OperationalStatus.StoppingMaintenance == windowsPhysicalDiskValueMap["Stopping Maintenance Mode"],
    "the storage status codes are Windows' own MSFT_PhysicalDisk ValueMap (decimal, as read)");
Assert(windowsPhysicalDiskValueMap.All(kv => MsftPhysicalDisk.OperationalStatus.Names[kv.Value] == kv.Key),
    "the decimal table and the hex ValueMap name the same states");

Console.WriteLine(failures == 0 ? "All cluster inventory tests passed" : $"{failures} cluster inventory test(s) FAILED");
return failures == 0 ? 0 : 1;
