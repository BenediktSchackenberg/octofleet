using System.Diagnostics;
using System.Reflection;
using System.Text.Json;
using OctofleetAgent.Service.Cluster;
using OctofleetAgent.Service.Cluster.Run;

// Self-contained checks of the cluster run's pretend mode with fake clusters (invented names, documentation domains).
var failures = 0;
void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

ClusterNodeItem Node(string name, int state = 0, int drain = 0) =>
    new(name, null, state, ClusterInventory.NodeStates.GetValueOrDefault(state, "Unknown"), drain,
        ClusterInventory.DrainStates.GetValueOrDefault(drain, "-"), null);
ClusterRoleItem Role(string name, string owner, string[]? preferred, int type = 111, bool core = false, List<ClusterResourceItem>? resources = null, int state = 0) =>
    new(name, null, type, ClusterInventory.GroupTypes.GetValueOrDefault(type, "Unknown"), core, state,
        ClusterInventory.GroupStates.GetValueOrDefault(state, "Unknown"), owner, preferred?.ToList(), true, null, null, 2000, new(), resources ?? new());
StorageNodeDisks Disks(string? node, int total, int maintenance = 0, int warning = 0) =>
    new(node, total, total - warning - maintenance, warning + maintenance, 0, 0, maintenance, new());
VirtualDiskItem Vd(string name, int health = 0, params string[] status) =>
    new(name, health, ClusterInventory.Health.GetValueOrDefault(health, "Unknown"), status.Length == 0 ? new() { "OK" } : status.ToList(), "Mirror", null, null);

const string S2dId = "6f1c2a10-1111-4b2b-9c3d-0a1b2c3d4e5f";
ClusterSnapshot S2d(Func<ClusterSnapshot, ClusterSnapshot>? change = null)
{
    var s = new ClusterSnapshot(S2dId, "S2DCLU", true,
        SnapshotPart<ClusterNodeItem>.Of(Node("S2N1"), Node("S2N2"), Node("S2N3")),
        SnapshotPart<ClusterRoleItem>.Of(
            Role("Cluster Group", "S2N1", null, 1, true),
            Role("VM1", "S2N2", new[] { "S2N2", "S2N3" }),
            Role("VM2", "S2N1", new[] { "S2N1", "S2N2" }),
            Role("VM3", "S2N3", new[] { "S2N1", "S2N3" })),
        SnapshotPart<VirtualDiskItem>.Of(Vd("Volume1"), Vd("Volume2")),
        SnapshotPart<StoragePoolItem>.Of(new StoragePoolItem("S2D on S2DCLU", 0, "Healthy", new() { "OK" }, false, null, null)),
        SnapshotPart<StorageNodeDisks>.Of(Disks("S2N1", 6), Disks("S2N2", 6), Disks("S2N3", 6)),
        SnapshotPart<StorageJobItem>.Of());
    return change == null ? s : change(s);
}
PretendRequest Req(string node, bool last = false, string? clusterId = S2dId) => new("run-1", node, clusterId, 1, 3, last, 120, 60);
RunStepReport Step(NodeRunReport r, string step) => r.Steps.Single(s => s.Step == step);
RunCheck Check(NodeRunReport r, string step, string id) => Step(r, step).Checks.Single(c => c.Id == id);
bool Stops(NodeRunReport r, string checkId) =>
    r.StopStep == RunSteps.Precheck && Check(r, RunSteps.Precheck, checkId).Ok == false
    && r.Steps.Skip(1).All(s => s.Decision == RunDecisions.NotReached);

// === a healthy 3-node S2D cluster ===
var healthy = ClusterRunPlanner.Evaluate(S2d(), Req("S2N2"), "S2N2");
Assert(healthy.StopStep == null && Step(healthy, RunSteps.Precheck).Decision == RunDecisions.WouldDo, "S2D healthy: every check passes");
Assert(healthy.Steps.Select(s => s.Step).SequenceEqual(RunSteps.All), "the steps in their order");
Assert(Check(healthy, RunSteps.Precheck, "nodes_up").Value == "S2N1 Up, S2N2 Up, S2N3 Up", "nodes: the values read");
Assert(Check(healthy, RunSteps.Precheck, "storage_jobs").Value == "none" && Check(healthy, RunSteps.Precheck, "cau").Value == "no CAU role",
    "no storage job, no CAU role");
Assert(Check(healthy, RunSteps.Precheck, "target_scale_unit").Value == "0 of 6 in maintenance", "the node's scale unit: 0 of 6 in maintenance");
var drain = Step(healthy, RunSteps.Drain);
Assert(drain.Command == "Suspend-ClusterNode -Name 'S2N2' -Drain -Wait", "drain: the command");
Assert(drain.Details!.Single() == "VM VM1 would move to S2N3 (preferred owners: S2N2, S2N3)", "drain: VM1 to its next preferred owner");
var mOn = Step(healthy, RunSteps.MaintenanceOn);
Assert(mOn.Decision == RunDecisions.WouldDo && mOn.Action.Contains("scale unit S2N2: 6 disks") && mOn.Action.Contains("120 s"),
    "maintenance on: scale unit, 6 disks, the 120 s wait");
Assert(mOn.Command!.Contains("Where-Object FriendlyName -eq 'S2N2' | Enable-StorageMaintenanceMode"), "maintenance on: the command");
Assert(Step(healthy, RunSteps.MaintenanceOff).Command!.EndsWith("Disable-StorageMaintenanceMode"), "maintenance off: the command");
Assert(Step(healthy, RunSteps.Resume).Command == "Resume-ClusterNode -Name 'S2N2' -Failback NoFailBack", "resume without failback");
Assert(Step(healthy, RunSteps.Failback).Details!.Single() == "VM VM1 would fail back to S2N2"
    && Step(healthy, RunSteps.Failback).Command == "Resume-ClusterNode -Name 'S2N2' -Failback Immediate", "failback: VM1 back to S2N2");
var reb = Step(healthy, RunSteps.Rebalance);
Assert(reb.Details!.Single() == "VM VM3 would move from S2N3 to its first preferred owner S2N1"
    && reb.Command == "Move-ClusterVirtualMachineRole -Name 'VM3' -Node 'S2N1' -MigrationType Live", "rebalance: VM3 to its first preferred owner, live");
var wait = Step(healthy, RunSteps.WaitHealthy);
Assert(wait.Action.Contains("60 min") && wait.Checks.Select(c => c.Id).SequenceEqual(new[] { "now_nodes_up", "now_storage_jobs", "now_virtual_disks", "now_disks_maintenance" }),
    "wait: the time limit and the four conditions with their values now");

var n1 = ClusterRunPlanner.Evaluate(S2d(), Req("S2N1"), "s2n1.example.test");
Assert(Check(n1, RunSteps.Precheck, "local_node").Ok == true, "the local name matches short and any case");
Assert(Step(n1, RunSteps.Drain).Details!.Contains("core group Cluster Group would move to a node the cluster chooses: S2N2 or S2N3 (preferred owners unknown)")
    && Step(n1, RunSteps.Drain).Details!.Contains("VM VM2 would move to S2N2 (preferred owners: S2N1, S2N2)"), "drain: the core group and VM2");
Assert(Step(n1, RunSteps.Failback).Details!.SequenceEqual(new[] { "VM VM2 would fail back to S2N1" }), "failback leaves the core group alone");

// === stop conditions ===
var job = ClusterRunPlanner.Evaluate(S2d(s => s with { Jobs = SnapshotPart<StorageJobItem>.Of(new StorageJobItem("Volume1-Repair", 4, "Running", true, 45, null, null)) }), Req("S2N2"), "S2N2");
Assert(Stops(job, "storage_jobs") && Check(job, RunSteps.Precheck, "storage_jobs").Value == "Volume1-Repair Running 45%", "a storage job running: stop, with its name and percent");
Assert(Step(job, RunSteps.Drain).Reason.StartsWith("not reached: the run would stop at precheck"), "after the stop: not reached");

var partial = ClusterRunPlanner.Evaluate(S2d(s => s with { Disks = SnapshotPart<StorageNodeDisks>.Of(Disks("S2N1", 6, 2), Disks("S2N2", 6), Disks("S2N3", 6)) }), Req("S2N1"), "S2N1");
Assert(Stops(partial, "target_scale_unit") && Check(partial, RunSteps.Precheck, "target_scale_unit").Value.Contains("2 of 6 in maintenance - partly in maintenance"),
    "the target partly in maintenance: stop");
var full = ClusterRunPlanner.Evaluate(S2d(s => s with { Disks = SnapshotPart<StorageNodeDisks>.Of(Disks("S2N1", 6, 6), Disks("S2N2", 6), Disks("S2N3", 6)) }), Req("S2N1"), "S2N1");
Assert(Stops(full, "target_scale_unit") && Check(full, RunSteps.Precheck, "target_scale_unit").Value.Contains("already in maintenance (reported, not touched)"),
    "the target already in maintenance: reported, stop");
var other = ClusterRunPlanner.Evaluate(S2d(s => s with { Disks = SnapshotPart<StorageNodeDisks>.Of(Disks("S2N1", 6, 6), Disks("S2N2", 6), Disks("S2N3", 6)) }), Req("S2N2"), "S2N2");
Assert(Stops(other, "other_scale_units") && Check(other, RunSteps.Precheck, "other_scale_units").Value == "S2N1: 6 of 6", "another scale unit in maintenance: stop");
var lost = ClusterRunPlanner.Evaluate(S2d(s => s with { Disks = SnapshotPart<StorageNodeDisks>.Of(Disks(null, 18)) }), Req("S2N2"), "S2N2");
Assert(Stops(lost, "target_scale_unit") && Check(lost, RunSteps.Precheck, "target_scale_unit").Value.Contains("not found (18 disks of no known node)"),
    "the node's disks not known: stop (unknown is never fine)");
var down = ClusterRunPlanner.Evaluate(S2d(s => s with { Nodes = SnapshotPart<ClusterNodeItem>.Of(Node("S2N1"), Node("S2N2"), Node("S2N3", 1)) }), Req("S2N2"), "S2N2");
Assert(Stops(down, "nodes_up") && Check(down, RunSteps.Precheck, "nodes_up").Value == "S2N1 Up, S2N2 Up, S2N3 Down", "a node Down: stop");
var paused = ClusterRunPlanner.Evaluate(S2d(s => s with { Nodes = SnapshotPart<ClusterNodeItem>.Of(Node("S2N1"), Node("S2N2", 2, 2), Node("S2N3")) }), Req("S2N2"), "S2N2");
Assert(paused.StopStep == RunSteps.Precheck && Check(paused, RunSteps.Precheck, "target_not_paused").Ok == false
    && Check(paused, RunSteps.Precheck, "target_not_paused").Value == "Paused, drain Completed", "the target already paused: reported, stop");
var vd = ClusterRunPlanner.Evaluate(S2d(s => s with { VirtualDisks = SnapshotPart<VirtualDiskItem>.Of(Vd("Volume1"), Vd("Volume2", 1, "Degraded", "Incomplete")) }), Req("S2N2"), "S2N2");
Assert(Stops(vd, "virtual_disks") && Check(vd, RunSteps.Precheck, "virtual_disks").Value.Contains("Volume2 Warning/Degraded+Incomplete"), "a virtual disk degraded: stop");
var warnDisk = ClusterRunPlanner.Evaluate(S2d(s => s with { Disks = SnapshotPart<StorageNodeDisks>.Of(Disks("S2N1", 6), Disks("S2N2", 6), Disks("S2N3", 6, 0, 1)) }), Req("S2N2"), "S2N2");
Assert(Stops(warnDisk, "pool_disks") && Check(warnDisk, RunSteps.Precheck, "pool_disks").Value == "18 disks, 1 not Healthy", "a pool disk not healthy: stop");
var unread = ClusterRunPlanner.Evaluate(S2d(s => s with { VirtualDisks = SnapshotPart<VirtualDiskItem>.Failed("timed out after 20 s") }), Req("S2N2"), "S2N2");
Assert(Stops(unread, "parts_read") && Check(unread, RunSteps.Precheck, "parts_read").Value.Contains("virtualDisks: timed out after 20 s"),
    "a part not read: stop, never healthy");
var cau = ClusterRunPlanner.Evaluate(S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(s.Roles.Items!.Append(Role("S2DCLU-CAU", "S2N3", null, 117)).ToArray()) }), Req("S2N2"), "S2N2");
Assert(Stops(cau, "cau") && Check(cau, RunSteps.Precheck, "cau").Value == "CAU role: S2DCLU-CAU", "Windows CAU configured (group type): stop");
var cauRes = ClusterRunPlanner.Evaluate(S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(s.Roles.Items!.Append(Role("Updating", "S2N3", null, 9999,
    resources: new() { new ClusterResourceItem("CAUS2DCLU", "ClusterAwareUpdatingResource", 2, "Online") })).ToArray()) }), Req("S2N2"), "S2N2");
Assert(Stops(cauRes, "cau"), "Windows CAU configured (resource type): stop");
var wrong = ClusterRunPlanner.Evaluate(S2d(), Req("S2N2"), "S2N3");
Assert(Stops(wrong, "local_node"), "a job that reached another node: stop");
var otherCluster = ClusterRunPlanner.Evaluate(S2d(), Req("S2N2", clusterId: "{11111111-2222-3333-4444-555555555555}"), "S2N2");
Assert(Stops(otherCluster, "cluster_id"), "a node of another cluster: stop");
var s2dUnknown = ClusterRunPlanner.Evaluate(S2d(s => s with { S2d = null }), Req("S2N2"), "S2N2");
Assert(Check(s2dUnknown, RunSteps.Precheck, "s2d_known").Ok == false && s2dUnknown.StopStep == RunSteps.Precheck, "S2D unknown: stop");

// === a 2-node file server cluster, its role's affinity to node 1 ===
const string FsId = "{0a5b8c41-2222-4c1d-8e2f-1a2b3c4d5e6f}";
ClusterSnapshot Fs(string owner) => new(FsId, "FSCLU", false,
    SnapshotPart<ClusterNodeItem>.Of(Node("FSN1"), Node("FSN2")),
    SnapshotPart<ClusterRoleItem>.Of(Role("Cluster Group", "FSN2", null, 1, true), Role("FS-DATA", owner, new[] { "FSN1", "FSN2" }, 100)));
var fs1 = ClusterRunPlanner.Evaluate(Fs("FSN1"), Req("FSN1", true, FsId), "FSN1");
Assert(fs1.StopStep == null && Check(fs1, RunSteps.Precheck, "storage").Ok == null, "file server cluster: no storage checks, nothing stops");
Assert(Step(fs1, RunSteps.MaintenanceOn).Decision == RunDecisions.Skip && Step(fs1, RunSteps.MaintenanceOff).Decision == RunDecisions.Skip
    && Step(fs1, RunSteps.MaintenanceOn).Reason == "the cluster has no S2D", "no S2D: the storage steps are skipped");
Assert(Step(fs1, RunSteps.Drain).Details!.Single() == "role FS-DATA would move to FSN2 (preferred owners: FSN1, FSN2)", "drain: the file server role to node 2");
Assert(Step(fs1, RunSteps.Failback).Details!.Single() == "role FS-DATA would fail back to FSN1", "the role's affinity: back to node 1");
var fs2 = ClusterRunPlanner.Evaluate(Fs("FSN2"), Req("FSN2", false, FsId), "FSN2");
Assert(Step(fs2, RunSteps.Rebalance).Command == "Move-ClusterGroup -Name 'FS-DATA' -Node 'FSN1'"
    && Step(fs2, RunSteps.Rebalance).Details!.Single() == "role FS-DATA would move from FSN2 to its first preferred owner FSN1",
    "the role off its preferred owner: moved to node 1 (Move-ClusterGroup)");
Assert(Step(fs2, RunSteps.WaitHealthy).Checks.Select(c => c.Id).SequenceEqual(new[] { "now_nodes_up" }), "no S2D: the wait is for the nodes only");

// === a cluster without S2D and without preferred owners ===
var gen = new ClusterSnapshot(null, "GENCLU", false, SnapshotPart<ClusterNodeItem>.Of(Node("GN1"), Node("GN2"), Node("GN3")),
    SnapshotPart<ClusterRoleItem>.Of(Role("APP", "GN1", Array.Empty<string>(), 107)));
var g1 = ClusterRunPlanner.Evaluate(gen, Req("GN1", false, null), "GN1");
Assert(g1.StopStep == null && Step(g1, RunSteps.Drain).Details!.Single() == "role APP would move to a node the cluster chooses: GN2 or GN3 (no preferred owners)",
    "no preferred owners: the cluster chooses");
Assert(Step(g1, RunSteps.Rebalance).Decision == RunDecisions.Skip, "no preferred owners: nothing to rebalance");
var single = ClusterRunPlanner.Evaluate(gen with { Nodes = SnapshotPart<ClusterNodeItem>.Of(Node("GN1"), Node("GN2", 1), Node("GN3", 1)) }, Req("GN1", false, null), "GN1");
Assert(single.StopStep == RunSteps.Precheck, "the only node Up: stop already at the checks");
Assert(ClusterRunPlanner.Q("it's") == "'it''s'", "names quoted for PowerShell");

// === the executor: payload, reader, report, log ===
var reader = new FakeReader(new ClusterReadResult(S2d(), "S2N2", null, 840, 35));
var payload = JsonSerializer.Serialize(new { runId = "run-7", mode = "pretend", node = "S2N2", clusterId = S2dId, position = 2, count = 3, last = false });
var lines = new List<string>();
var report = ClusterPretendExecutor.Run(payload, reader, (l, t) => lines.Add($"{l} {t}"), "0.12.1.0");
Assert(report.Error == null && report.RunId == "run-7" && report.ReadMs == 840 && report.CpuMs == 35 && report.AgentVersion == "0.12.1.0",
    "the executor: run, timings and version in the report");
Assert(lines.Any(l => l.Contains("check storage_jobs = none (expected none; reads MSFT_StorageJob.JobState (not Completed)) -> ok"))
    && lines.Any(l => l.Contains("drain: decision would_do") && l.Contains("[Suspend-ClusterNode -Name 'S2N2' -Drain -Wait]"))
    && lines.Any(l => l.Contains("start - read-only checks only")) && lines.Count <= report.Log.Count + 1 && report.Log.Count <= ClusterPretendExecutor.MaxLogLines + 1, "the log: every check, value, decision and command");
var asJson = JsonSerializer.Serialize(report, new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase });
Assert(asJson.Contains("\"kind\":\"cluster_run_report\"") && asJson.Contains("\"steps\":[") && asJson.Contains("\"stopStep\":null"), "the report as JSON");
Assert(asJson.Length < 50_000, $"a 3-node report fits the job output ({asJson.Length} chars)");
foreach (var mode in new[] { "confirm", "auto", "", "PRETEND" })
{
    var refused = ClusterPretendExecutor.Run(JsonSerializer.Serialize(new { runId = "r", mode, node = "S2N2" }), reader, (_, _) => { }, null);
    Assert(refused.Error != null && refused.Error.StartsWith("refused: a cluster_pretend job only pretends") && refused.Steps.Count == 0,
        $"mode \"{mode}\": refused, nothing evaluated");
}
Assert(ClusterPretendExecutor.Run("{not json", reader, (_, _) => { }, null).Error!.StartsWith("refused: the job's payload is not readable"), "a broken payload: refused");
Assert(ClusterPretendExecutor.Run("{\"mode\":\"pretend\",\"runId\":\"r\"}", reader, (_, _) => { }, null).Error == "refused: the job names no run or no node", "no node: refused");
var failing = ClusterPretendExecutor.Run(payload, new FakeReader(null), (_, _) => { }, null);
Assert(failing.Error == "the cluster could not be read: InvalidOperationException: WMI provider failure", "a reader that throws: the reason, no steps");
var notMember = ClusterPretendExecutor.Run(payload, new FakeReader(new ClusterReadResult(null, "S2N2", "this machine is not a failover cluster node", 3, 1)), (_, _) => { }, null);
Assert(notMember.Error == "the cluster could not be read: this machine is not a failover cluster node", "not a cluster node: the reason");

// === from the WMI answers (ClusterInventory.Build) to the decision ===
Dictionary<string, object?> Row(params (string Key, object? Value)[] values)
{
    var row = new Dictionary<string, object?>(StringComparer.OrdinalIgnoreCase);
    foreach (var (k, v) in values) row[k] = v;
    return row;
}
string GroupPath(string name) => $"\\\\S2N1\\root\\MSCluster:MSCluster_ResourceGroup.Name=\"{name}\"";
string NodePath(string name) => $"\\\\S2N1\\root\\MSCluster:MSCluster_Node.Name=\"{name}\"";
var built = ClusterInventory.Build(new ClusterInventoryInput
{
    ReadAt = new DateTimeOffset(2026, 12, 17, 9, 0, 0, TimeSpan.Zero),
    Cluster = WmiRows.Of(Row(("Name", "S2DCLU"), ("Id", S2dId), ("S2DEnabled", 1u))),
    Nodes = new WmiRows(new[] { Row(("Name", "S2N1"), ("State", 0u)), Row(("Name", "S2N2"), ("State", 0u)) }, null, 12),
    Groups = WmiRows.Of(Row(("Name", "VMA"), ("GroupType", 111u), ("State", 0u), ("OwnerNode", "S2N1"))),
    PreferredOwners = WmiRows.Of(Row(("GroupComponent", GroupPath("VMA")), ("PartComponent", NodePath("S2N1"))),
                                 Row(("GroupComponent", GroupPath("VMA")), ("PartComponent", NodePath("S2N2")))),
    Resources = WmiRows.Of(), GroupResources = WmiRows.Of(), Csvs = WmiRows.Of(), CsvResources = WmiRows.Of(),
    ResourceDisks = WmiRows.Of(), DiskPartitionLinks = WmiRows.Of(), DiskPartitions = WmiRows.Of(),
    Pools = WmiRows.Of(Row(("FriendlyName", "S2D pool"), ("IsPrimordial", false), ("HealthStatus", (ushort)0), ("OperationalStatus", new ushort[] { 2 }))),
    VirtualDisks = WmiRows.Of(Row(("FriendlyName", "Volume1"), ("HealthStatus", (ushort)0), ("OperationalStatus", new ushort[] { 2 }))),
    PhysicalDisks = WmiRows.Of(), StorageNodes = WmiRows.Of(), NodeDisks = WmiRows.Of(),
    Jobs = WmiRows.Failed("timed out after 20 s", 20000),
});
var fromWmi = ClusterSnapshot.From(built);
Assert(fromWmi.Nodes.Items!.Count == 2 && fromWmi.Roles.Items!.Single().PreferredOwners!.SequenceEqual(new[] { "S2N1", "S2N2" })
    && fromWmi.Jobs!.Error == "timed out after 20 s" && fromWmi.PartMs["nodes"] == 12 && fromWmi.PartMs["jobs"] == 20000,
    "the snapshot from the inventory: items, preferred owners, a timed-out part with its reason and the cost");
var wmiPlan = ClusterRunPlanner.Evaluate(fromWmi, Req("S2N1", false, S2dId), "S2N1");
Assert(Stops(wmiPlan, "parts_read") && Check(wmiPlan, RunSteps.Precheck, "parts_read").Value.Contains("jobs: timed out after 20 s"),
    "a timed-out storage job query stops the run (unknown is never healthy)");
Assert(Step(wmiPlan, RunSteps.Drain).Details!.Single() == "VM VMA would move to S2N2 (preferred owners: S2N1, S2N2)", "drain prediction from the WMI answers");
var noParts = ClusterSnapshot.From(new ClusterInventoryReport { Name = "X", S2d = false });
Assert(noParts.Nodes.Error == "not read" && noParts.Roles.Error == "not read", "missing parts: not read");

// === pretend cannot change anything ===
// 1. this project compiles no code that changes a cluster or restarts (see the .csproj); a reference would not build.
var assembly = typeof(ClusterPretendExecutor).Assembly;
var forbiddenTypes = new[] { "SystemRestart", "RestartCall", "ClusterActions", "ClusterStepExecutor", "PatchInstaller", "JobPoller" };
Assert(!assembly.GetTypes().Any(t => forbiddenTypes.Contains(t.Name)), "no restart or cluster-changing type is compiled with the pretend run");
// 2. what the executor is given: a reader with one method, Read
var readerMethods = typeof(IClusterReader).GetMethods();
Assert(readerMethods.Length == 1 && readerMethods[0].Name == "Read", "IClusterReader has one method: Read");
var run = typeof(ClusterPretendExecutor).GetMethod("Run")!;
Assert(run.GetParameters().Select(p => p.ParameterType).SequenceEqual(new[] { typeof(string), typeof(IClusterReader), typeof(Action<string, string>), typeof(string) }),
    "the executor gets the payload, the reader, the log and the version - nothing else");
// 3. the source of the pretend path and its readers: none of the APIs that start a process, call a WMI method, write
// the registry or restart (the commands in the report are text, not calls)
var root = FindRepo();
var sources = new[]
{
    "Cluster/Run/ClusterRunModel.cs", "Cluster/Run/ClusterSnapshot.cs", "Cluster/Run/ClusterRunPlanner.cs",
    "Cluster/Run/ClusterPretendExecutor.cs", "Cluster/Run/WmiClusterReader.cs", "Cluster/ClusterInventoryProbe.cs", "Cluster/ClusterProbe.cs",
};
var forbiddenApis = new[] { "Process.Start", "ProcessStartInfo", "InvokeMethod", "SystemRestart", "RestartCall", ".Put(", "SetValue(",
    "CreateSubKey", "DeleteValue", "File.Write", "File.Delete", "PowerShell.Create", "ClusterActions", "ClusterStepExecutor", "ExitWindowsEx",
    "InitiateShutdown", "InitiateSystemShutdown", "DllImport", "LibraryImport" };
foreach (var file in sources)
{
    var text = File.ReadAllText(Path.Combine(root, "src/OctofleetAgent.Service", file));
    var hits = forbiddenApis.Where(api => text.Contains(api, StringComparison.Ordinal)).ToList();
    Assert(hits.Count == 0, $"{file}: no changing API ({(hits.Count == 0 ? "none found" : string.Join(", ", hits))})");
}
// 4. the job route: only the pretend type reaches the pretend executor, and only after its own path (no pre/post script)
var poller = File.ReadAllText(Path.Combine(root, "src/OctofleetAgent.Service/JobPoller.cs"));
Assert(poller.Contains("if (job.CommandType == Cluster.Run.ClusterPretendExecutor.CommandType)")
    && poller.IndexOf("ExecuteClusterPretendAsync(baseUrl, job, ct)", StringComparison.Ordinal) < poller.IndexOf("job.PreScript", StringComparison.Ordinal),
    "JobPoller routes cluster_pretend to its own path before any pre/post script");

// === cost: a large cluster ===
var big = new ClusterSnapshot(S2dId, "BIG", true,
    SnapshotPart<ClusterNodeItem>.Of(Enumerable.Range(1, 16).Select(i => Node($"BN{i}")).ToArray()),
    SnapshotPart<ClusterRoleItem>.Of(Enumerable.Range(1, 500).Select(i => Role($"VM{i}", $"BN{i % 16 + 1}", new[] { $"BN{(i + 1) % 16 + 1}", $"BN{i % 16 + 1}" })).ToArray()),
    SnapshotPart<VirtualDiskItem>.Of(Enumerable.Range(1, 32).Select(i => Vd($"Volume{i}")).ToArray()),
    SnapshotPart<StoragePoolItem>.Of(new StoragePoolItem("pool", 0, "Healthy", new() { "OK" }, false, null, null)),
    SnapshotPart<StorageNodeDisks>.Of(Enumerable.Range(1, 16).Select(i => Disks($"BN{i}", 26)).ToArray()),
    SnapshotPart<StorageJobItem>.Of());
var cpu0 = Process.GetCurrentProcess().TotalProcessorTime;
var watch = Stopwatch.StartNew();
NodeRunReport? bigReport = null;
for (var i = 0; i < 20; i++)
    bigReport = ClusterRunPlanner.Evaluate(big, Req("BN3", true), "BN3");
watch.Stop();
var cpuMs = (Process.GetCurrentProcess().TotalProcessorTime - cpu0).TotalMilliseconds;
var bigJson = JsonSerializer.Serialize(bigReport, new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase });
Console.WriteLine($"COST  16 nodes, 500 VMs, 416 disks: {watch.Elapsed.TotalMilliseconds / 20:0.00} ms per evaluation, {cpuMs / 20:0.00} ms CPU, report {bigJson.Length} chars");
Assert(watch.Elapsed.TotalMilliseconds / 20 < 200, "a large cluster is planned in well under 200 ms");
Assert(bigJson.Length < 40_000 && Step(bigReport!, RunSteps.Rebalance).Details!.Last().StartsWith("... and "), $"the large report stays bounded ({bigJson.Length} chars; lists cut at {ClusterRunPlanner.MaxListed})");

Console.WriteLine(failures == 0 ? "All cluster run (pretend) tests passed." : $"{failures} cluster run test(s) FAILED.");
return failures == 0 ? 0 : 1;

static string FindRepo()
{
    foreach (var start in new[] { Directory.GetCurrentDirectory(), AppContext.BaseDirectory })
    {
        for (var dir = new DirectoryInfo(start); dir != null; dir = dir.Parent)
            if (Directory.Exists(Path.Combine(dir.FullName, "src/OctofleetAgent.Service")))
                return dir.FullName;
    }
    throw new DirectoryNotFoundException("the repository root (src/OctofleetAgent.Service) was not found");
}

sealed class FakeReader : IClusterReader
{
    private readonly ClusterReadResult? _result;
    public FakeReader(ClusterReadResult? result) => _result = result;
    public ClusterReadResult Read() => _result ?? throw new InvalidOperationException("WMI provider failure");
}
