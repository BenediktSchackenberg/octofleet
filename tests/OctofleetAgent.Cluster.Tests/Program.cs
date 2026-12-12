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
var names = ClusterInventory.ValueNames(new[] { "0", "2", "0xD012", "53265", "..", "0xD00D" },
                                        new[] { "Unknown", "OK", "In Maintenance Mode", "Starting Maintenance Mode", "Reserved", " " });
Assert(names[0xD012] == "In Maintenance Mode" && names[53265] == "Starting Maintenance Mode" && names[2] == "OK",
    "ValueMap/Values: hex and decimal codes");
Assert(!names.ContainsKey(0xD00D) && names.Count == 4, "ranges and empty names skipped");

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
            ("HealthStatus", (ushort)(maintenance ? 1 : 0)), ("OperationalStatus", maintenance ? new ushort[] { 0xD012 } : new ushort[] { 2 }),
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
        ["MSFT_PhysicalDisk.OperationalStatus"] = new Dictionary<int, string> { [2] = "OK", [0xD012] = "In Maintenance Mode" },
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
Assert(perNode[0].Disks.Count == 0 && perNode[2].Disks.Count == 4, "disk items: only those not Healthy and OK");
Assert(perNode[2].Disks[0].OperationalStatus.SequenceEqual(new[] { "In Maintenance Mode" }), "the machine's own status name for 0xD012");
Assert(sd.Parts["disks"].Ms == 812 && sd.Parts["disks"].Notes == null, "the query time per part");
var jobs = (List<StorageJobItem>)sd.Parts["jobs"].Items!;
Assert(jobs.Count == 1 && jobs[0] is { Name: "Volume1-Repair", StateName: "Running", Running: true, Percent: 45, BytesTotal: 220 },
    "the running repair job at 45 %; the completed one left out");
var csv = ((List<ClusterCsvItem>)sd.Parts["csvs"].Items!).Single();
Assert(csv is { OwnerNode: "S2N2", StateName: "Online", FaultStateName: "No faults" }, "CSV with its owner node from its resource");
Assert(((List<ClusterRoleItem>)sd.Parts["roles"].Items!).Single() is { TypeName: "Virtual machine", PreferredOwners.Count: 0 },
    "a VM role without preferred owners: an empty list, not unknown");

// without the documented-only names: the undocumented code shown as hex; maintenance from OperationalDetails
var noNames = ClusterInventory.Build(s2d with { StatusNames = null });
var group3 = ((List<StorageNodeDisks>)noNames.Parts["disks"].Items!)[2];
Assert(group3.Disks[0].OperationalStatus.SequenceEqual(new[] { "0xD012" }) && group3.Maintenance == 0,
    "without the class definition: the code as hex, not counted as maintenance (unknown, not guessed)");
var withDetails = disks.Select(d => (IReadOnlyDictionary<string, object?>)new Dictionary<string, object?>(d, StringComparer.OrdinalIgnoreCase)).ToList();
((Dictionary<string, object?>)withDetails[8])["OperationalDetails"] = new[] { "In Maintenance Mode" };
var details = ClusterInventory.Build(s2d with { StatusNames = null, PhysicalDisks = new WmiRows(withDetails, null, 1) });
Assert(((List<StorageNodeDisks>)details.Parts["disks"].Items!)[2].Maintenance == 1, "maintenance from OperationalDetails");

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

// === cost: a large cluster (16 nodes, 500 roles, 2000 disks) ===
var bigDisks = new List<IReadOnlyDictionary<string, object?>>();
var bigLinks = new List<IReadOnlyDictionary<string, object?>>();
var bigNodes = Enumerable.Range(0, 16).Select(i => (IReadOnlyDictionary<string, object?>)Row(("ObjectId", $"SN{i}"), ("Name", $"N{i}"))).ToList();
for (var i = 0; i < 2000; i++)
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
ClusterInventory.Build(big);  // warm up
var cpu0 = Process.GetCurrentProcess().TotalProcessorTime;
var watch = Stopwatch.StartNew();
ClusterInventoryReport? bigReport = null;
for (var i = 0; i < 20; i++) bigReport = ClusterInventory.Build(big);
var perBuild = watch.Elapsed.TotalMilliseconds / 20;
var cpuPerBuild = (Process.GetCurrentProcess().TotalProcessorTime - cpu0).TotalMilliseconds / 20;
var bigJson = JsonSerializer.Serialize(new ClusterReport { Member = true, State = "member", Inventory = bigReport }, json);
Console.WriteLine($"COST  large cluster (16 nodes, 500 roles, 2000 disks, 32000 links): build {perBuild:0.0} ms, CPU {cpuPerBuild:0.0} ms, JSON {bigJson.Length / 1024} KB; " +
                  $"S2D 3-node fixture JSON {JsonSerializer.Serialize(sd, json).Length / 1024.0:0.0} KB");
Assert(((List<StorageNodeDisks>)bigReport!.Parts["disks"].Items!).All(g => g.Total == 125), "large cluster: 125 disks per node");
Assert(perBuild < 500, $"large cluster built in under 0.5 s ({perBuild:0.0} ms)");

Console.WriteLine(failures == 0 ? "All cluster inventory tests passed" : $"{failures} cluster inventory test(s) FAILED");
return failures == 0 ? 0 : 1;
