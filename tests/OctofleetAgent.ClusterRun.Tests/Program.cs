using System.Globalization;
using System.Diagnostics;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using OctofleetAgent.Service.Cluster;
using OctofleetAgent.Service.Cluster.Run;

// Self-contained checks of the cluster run's pretend mode with fake clusters (invented names, documentation domains).
var failures = 0;
void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

// C7-1: the templates of every code the planner uses, as it uses them (Tx.Observer: tests only)
var runTemplates = new Dictionary<string, (string One, string? Other)>(StringComparer.Ordinal);
var templateConflicts = new List<string>();
Tx.Observer = (code, one, other) =>
{
    if (runTemplates.TryGetValue(code, out var seen) && seen != (one, other))
        templateConflicts.Add(code);
    runTemplates[code] = (one, other);
};

ClusterNodeItem Node(string name, int state = 0, int drain = 0) =>
    new(name, null, state, ClusterInventory.NodeStates.GetValueOrDefault(state, "Unknown"), drain,
        ClusterInventory.DrainStates.GetValueOrDefault(drain, "-"), null);
ClusterRoleItem Role(string name, string owner, string[]? preferred, int type = 111, bool core = false, List<ClusterResourceItem>? resources = null, int state = 0) =>
    new(name, null, type, ClusterInventory.GroupTypes.GetValueOrDefault(type, "Unknown"), core, state,
        ClusterInventory.GroupStates.GetValueOrDefault(state, "Unknown"), owner, preferred?.ToList(), true, null, null, 2000, new(), resources ?? new());
// the S2D Health Service's group as the lab read it (2026-12-20): GroupType 123 with Health (Health Service), SDDC
// Management and the performance history disk, all Online
ClusterRoleItem Sddc(string owner, int groupState = 0, int healthState = 2) => Role("SDDC Group", owner, null, 123, true, new()
{
    new ClusterResourceItem("Cluster Virtual Disk (ClusterPerformanceHistory)", "Physical Disk", 2, "Online"),
    new ClusterResourceItem("Health", "Health Service", healthState, ClusterInventory.ResourceStates[healthState]),
    new ClusterResourceItem("SDDC Management", "SDDC Management", 2, "Online"),
}, groupState);
StorageNodeDisks Disks(string? node, int total, int maintenance = 0, int warning = 0) =>
    new(node, total, total - warning - maintenance, warning + maintenance, 0, 0, maintenance, new());
// a virtual disk as Windows reports it: HealthStatus and the OperationalStatus codes with their names (decided by the codes)
VirtualDiskItem Vd(string name, int health = 0, params string[] status)
{
    var names = status.Length == 0 ? new List<string> { "OK" } : status.ToList();
    return new(name, health, ClusterInventory.Health.GetValueOrDefault(health, "Unknown"), names, "Mirror", null, null,
        names.Select(n => MsftVirtualDisk.OperationalStatus.Names.Single(kv => kv.Value == n).Key).ToList());
}

// this node's own values: full language mode, memory and VMs read (the server's capacity check uses them)
NodeLocalReport Local(params VmItem[] vms) => new()
{
    ReadAt = "2026-12-17T09:00:00.000Z", TotalMb = 262144, FreeMb = 131072, Vms = vms.ToList(),
    Policy = new PowerShellPolicy { Locked = false, Reason = "full language mode" }, Exchange = false, HyperV = true, RestartPending = false,
    Build = "20348.2849", BuildNumber = 20348, Ubr = 2849, UpdateSource = "WSUS https://wsus.example.test:8531", AutoInstall = false, AutoUpdate = "AUOptions 3: downloads by itself, notifies before install - installs nothing by itself",
    // as the agent sends it: the text with its code (C7-1)
    T = Tx.Texts(("autoUpdate", NodeLocal.AutoUpdatePolicyTx(new NodeRegistry { AuOptions = 3 }).Text)),
};
VmItem Vm(string name, long mb, bool running = true) => new(name, Guid.NewGuid().ToString(), running ? 2 : 3, running ? "Running" : "Off",
    running, mb, false, null, null, running ? mb : 0, false);

const string S2dId = "6f1c2a10-1111-4b2b-9c3d-0a1b2c3d4e5f";
ClusterSnapshot S2d(Func<ClusterSnapshot, ClusterSnapshot>? change = null)
{
    var s = new ClusterSnapshot(S2dId, "S2DCLU", true,
        SnapshotPart<ClusterNodeItem>.Of(Node("S2N1"), Node("S2N2"), Node("S2N3")),
        SnapshotPart<ClusterRoleItem>.Of(
            Role("Cluster Group", "S2N1", null, 1, true),
            Sddc("S2N3"),
            Role("VM1", "S2N2", new[] { "S2N2", "S2N3" }),
            Role("VM2", "S2N1", new[] { "S2N1", "S2N2" }),
            Role("VM3", "S2N3", new[] { "S2N1", "S2N3" })),
        SnapshotPart<VirtualDiskItem>.Of(Vd("Volume1"), Vd("Volume2")),
        SnapshotPart<StoragePoolItem>.Of(new StoragePoolItem("S2D on S2DCLU", 0, "Healthy", new() { "OK" }, false, null, null)),
        SnapshotPart<StorageNodeDisks>.Of(Disks("S2N1", 6), Disks("S2N2", 6), Disks("S2N3", 6)),
        SnapshotPart<StorageJobItem>.Of(), null, SnapshotPart<HealthFaultItem>.Of()) { Local = Local(Vm("VM1", 8192)) };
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
Assert(drain.Details!.Single() == "VM VM1, 8 GB -> S2N3 (preferred owners: S2N2, S2N3) [VM: live migration: the VM keeps running]", "drain: VM1 to its next preferred owner, with its memory");
Assert(drain.Action == "would drain S2N2: VM1, 8 GB -> S2N3 (preferred owners: S2N2, S2N3)", "C1: the drain line names where each role goes");
var pre = Step(healthy, RunSteps.Precheck);
Assert(pre.Action == $"would check the cluster before touching S2N2: {pre.Checks.Count(c => c.Ok != null)} checks ok" && pre.Checks.Count(c => c.Ok != null) >= 14,
    $"C2: the precheck line counts the checks ({pre.Action})");
Assert(pre.Checks.All(c => c.Value.Length > 0 && c.Expected.Length > 0 && c.Reads.Length > 0), "C2: every check has its value, expectation and source");
var mOn = Step(healthy, RunSteps.MaintenanceOn);
Assert(mOn.Decision == RunDecisions.WouldDo && mOn.Action.Contains("all 6 disks of scale unit S2N2 are In Maintenance Mode") && mOn.Action.Contains("120 s"),
    "maintenance on: scale unit, 6 disks, the 120 s wait");
// C8-13: the pretend run checks the state the drain is expected to leave with the real run's rules (AfterDrain)
Assert(mOn.Checks.Single(c => c.Id == ClusterRunPlanner.ExpectedAfterDrain) is { Ok: true } model && model.Value == "7 checks would pass",
    $"C8-13: pretend - the checks after the drain pass on the modeled state (disks In Maintenance, virtual disks Degraded, repair Suspended): {mOn.Checks.Single(c => c.Id == ClusterRunPlanner.ExpectedAfterDrain).Value}");
var simple = ClusterRunPlanner.Evaluate(S2d(s => s with { VirtualDisks = SnapshotPart<VirtualDiskItem>.Of(Vd("Volume1"), Vd("Scratch") with { Resiliency = "Simple" }) }), Req("S2N2"), "S2N2");
Assert(simple.StopStep == RunSteps.MaintenanceOn && Step(simple, RunSteps.Precheck).Decision == RunDecisions.WouldDo
    && simple.StopReason!.StartsWith("after the drain: Every virtual disk is Healthy/OK, or Degraded only because the node's disks are away")
    && simple.StopReason.Contains("Scratch Unhealthy/Incomplete"),
    $"C8-13: a virtual disk without redundancy (Simple): the pretend run stops at maintenance_on - a real drain would leave it Incomplete ({simple.StopReason})");
var otherMaint = ClusterRunPlanner.Evaluate(S2d(s => s with { Pools = SnapshotPart<StoragePoolItem>.Of(new StoragePoolItem("S2D on S2DCLU", 0, "Healthy", new() { "OK" }, true, null, null)) }), Req("S2N2"), "S2N2");
Assert(otherMaint.StopStep is RunSteps.Precheck or RunSteps.MaintenanceOn, $"C8-13: a read-only pool stops the pretend run ({otherMaint.StopStep})");
Assert(mOn.Command!.Contains("Where-Object FriendlyName -eq 'S2N2' | Enable-StorageMaintenanceMode"), "maintenance on: the command");
// C9-10: Windows Server 2022+ (this snapshot: 20348) ends the storage maintenance on the resume - nothing to run;
// 2019 (17763) disables it before the resume (learn.microsoft.com maintain-servers)
Assert(Step(healthy, RunSteps.MaintenanceOff) is { Decision: RunDecisions.Skip, Command: null } off2022
    && off2022.Action == "Windows takes the disks of S2N2 out of maintenance on the resume (Windows Server 2022 and later, build 20348): nothing to run",
    $"maintenance off on 2022+: skipped, Windows ends it on the resume ({Step(healthy, RunSteps.MaintenanceOff).Action})");
static NodeLocalReport As2019(NodeLocalReport l)
{
    var copy = System.Text.Json.JsonSerializer.Deserialize<NodeLocalReport>(System.Text.Json.JsonSerializer.Serialize(l))!;
    copy.BuildNumber = 17763;
    copy.Build = "17763.6532";
    return copy;
}
// C9-11 (user 2026-12-20: only supported OS versions): the precheck stops a build outside Microsoft's support - another
// release (2012 R2 9600, Azure Stack HCI 23H2 25398), an unknown build, or a supported one past its end date (2016 after
// 2027-01-13) - before the drain; 2016 before its date, 2019, 2022, 2025 go on
static NodeLocalReport AsBuild(NodeLocalReport l, int? build, string readAt)
{
    var copy = System.Text.Json.JsonSerializer.Deserialize<NodeLocalReport>(System.Text.Json.JsonSerializer.Serialize(l))!;
    copy.BuildNumber = build;
    copy.Build = build?.ToString(System.Globalization.CultureInfo.InvariantCulture);
    copy.ReadAt = readAt;
    return copy;
}
foreach (var (build, readAt, ok) in new (int?, string, bool)[] {
    (9600, "2026-12-20T10:00:00.000Z", false), (25398, "2026-12-20T10:00:00.000Z", false), (null, "2026-12-20T10:00:00.000Z", false),
    (14393, "2027-01-12T10:00:00.000Z", true), (14393, "2027-01-13T10:00:00.000Z", false),
    (17763, "2026-12-20T10:00:00.000Z", true), (20348, "2026-12-20T10:00:00.000Z", true), (26100, "2026-12-20T10:00:00.000Z", true),
    (26100, "2034-11-15T10:00:00.000Z", false) })
{
    var plan = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = AsBuild(s.Local!, build, readAt) }), Req("S2N2"), "S2N2");
    var check = Step(plan, RunSteps.Precheck).Checks.Single(c => c.Id == "os_supported");
    Assert(check.Ok == ok && (ok ? plan.StopStep != RunSteps.Precheck : plan.StopStep == RunSteps.Precheck),
        $"C9-11: build {build?.ToString() ?? "unknown"} on {readAt[..10]}: {(ok ? "goes on" : "stopped before the drain")} ({check.Value}; stop {plan.StopStep})");
}
Assert(ClusterStepRules.SupportedReleases.Select(r => $"{r.Build} {r.SupportEnds:yyyy-MM-dd}").SequenceEqual(new[] {
    "14393 2027-01-13", "17763 2029-01-10", "20348 2031-10-15", "26100 2034-11-15" }),
    "C9-11: the releases and end dates are Microsoft's (lifecycle pages, release info; read 2026-12-20)");
var healthy2019 = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = As2019(s.Local!) }), Req("S2N2"), "S2N2");
Assert(Step(healthy2019, RunSteps.MaintenanceOff) is { Decision: RunDecisions.WouldDo } off2019 && off2019.Command!.EndsWith("Disable-StorageMaintenanceMode"),
    "maintenance off on 2019: the Disable command before the resume");
Assert(Step(healthy, RunSteps.Resume).Command == "Resume-ClusterNode -Name 'S2N2' -Failback NoFailBack", "resume without failback");
Assert(Step(healthy, RunSteps.Failback).Details!.Single() == "VM VM1 would move back to S2N2"
    && Step(healthy, RunSteps.Failback).Command == "Move-ClusterVirtualMachineRole -Name 'VM1' -Node 'S2N2' -MigrationType Live", "failback: VM1 back to S2N2, live");
var reb = Step(healthy, RunSteps.Rebalance);
Assert(reb.Details!.Single() == "VM VM3 would move from S2N3 to its first preferred owner S2N1"
    && reb.Command == "Move-ClusterVirtualMachineRole -Name 'VM3' -Node 'S2N1' -MigrationType Live", "rebalance: VM3 to its first preferred owner, live");
var wait = Step(healthy, RunSteps.WaitHealthy);
Assert(wait.Action.StartsWith("would wait until the cluster is healthy (up to 60 min): every node Up, the storage repair finished") && wait.Checks.Select(c => c.Id).SequenceEqual(new[] { "now_nodes_up", "now_storage_jobs", "now_virtual_disks", "now_health_service", "now_health_faults", "now_disks_maintenance" }),
    "wait: the time limit and the six conditions with their values now (C8-8: the Health Service; Q1: its faults)");

var n1 = ClusterRunPlanner.Evaluate(S2d(), Req("S2N1"), "s2n1.example.test");
Assert(Check(n1, RunSteps.Precheck, "local_node").Ok == true, "the local name matches short and any case");
Assert(Step(n1, RunSteps.Drain).Details!.Contains("core group Cluster Group -> the cluster picks between S2N2 and S2N3 (preferred owners unknown) [cluster group: the cluster's own group: moves with the drain]")
    && Step(n1, RunSteps.Drain).Details!.Contains("VM VM2, memory unknown -> S2N2 (preferred owners: S2N1, S2N2)") == false
    && Step(n1, RunSteps.Drain).Details!.Contains("VM VM2 -> S2N2 (preferred owners: S2N1, S2N2) [VM: live migration: the VM keeps running]"), "drain: the core group and VM2 (VM2 is not on this fake node's VM list)");
Assert(Step(n1, RunSteps.Failback).Details!.SequenceEqual(new[] { "core group Cluster Group would move back to S2N1", "VM VM2 would move back to S2N1" })
    && Step(n1, RunSteps.Failback).Command!.Contains("Move-ClusterGroup -Name 'Cluster Group' -Node 'S2N1'"), "failback: every drained role goes back, the core group too");

// === stop conditions ===
var job = ClusterRunPlanner.Evaluate(S2d(s => s with { Jobs = SnapshotPart<StorageJobItem>.Of(new StorageJobItem("Volume1-Repair", 4, "Running", true, 45, null, null)) }), Req("S2N2"), "S2N2");
Assert(Stops(job, "storage_jobs") && Check(job, RunSteps.Precheck, "storage_jobs").Value == "Volume1-Repair Running 45%", "a storage job running: stop, with its name and percent");
Assert(Step(job, RunSteps.Drain).Reason.StartsWith("not reached: the run would stop at precheck"), "after the stop: not reached");

// C9-15 (lab 2026-12-20: a pool Optimize New right after a failback stopped the next node's turn; it ended 45 s later):
// a storage check that failed only because Windows still works on the storage is marked Wait - the server reads again
StorageJobItem Job(string name, int state, string stateName) => new(name, state, stateName, state == 4, null, null, null);
ClusterSnapshot WithJobs(params StorageJobItem[] jobs) => S2d(s => s with { Jobs = SnapshotPart<StorageJobItem>.Of(jobs) });
ClusterStepRules.MarkStorageWaits(job, S2d(s => s with { Jobs = SnapshotPart<StorageJobItem>.Of(new StorageJobItem("Volume1-Repair", 4, "Running", true, 45, null, null)) }));
Assert(Check(job, RunSteps.Precheck, "storage_jobs").Wait == true && Stops(job, "storage_jobs"),
    "C9-15: a repair Running before the drain: the check is marked Wait (the agent still says stop - the server waits)");
Assert(ClusterStepRules.StorageWaitChecks(WithJobs(Job("Lab S2D-Optimize", 2, "New"), Job("LabVol1-Repair", 5, "Suspended"))).Contains("after_drain_storage_jobs"),
    "C9-15: an Optimize New beside a Suspended repair after the drain: wait (the lab case)");
foreach (var (state, name) in new[] { (10, "Exception"), (9, "Killed"), (8, "Terminated"), (6, "Shutting Down") })
    Assert(ClusterStepRules.StorageWaitChecks(WithJobs(Job("Volume1-Repair", 4, "Running"), Job("Pool-Optimize", state, name))).Count == 0,
        $"C9-15: a job {name} beside a running one: no wait - stop as before");
Assert(ClusterStepRules.StorageWaitChecks(WithJobs(Job("Volume1-Repair", 5, "Suspended"))).Count == 0,
    "C9-15: only a Suspended job, none working: no wait");
Assert(ClusterStepRules.StorageWaitChecks(S2d()).Count == 0, "C9-15: no job: nothing to wait for");
var syncing = S2d(s => s with { Jobs = SnapshotPart<StorageJobItem>.Of(Job("Volume1-Repair", 4, "Running")),
    VirtualDisks = SnapshotPart<VirtualDiskItem>.Of(Vd("Volume1", 1, "Degraded", "In Service"), Vd("Volume2")) });
Assert(ClusterStepRules.StorageWaitChecks(syncing).IsSupersetOf(new[] { "storage_jobs", "virtual_disks", "now_virtual_disks" }),
    "C9-15: a resync running with a virtual disk Warning/Degraded: the job and the virtual disk checks wait");
var broken = syncing with { VirtualDisks = SnapshotPart<VirtualDiskItem>.Of(Vd("Volume1", 2, "Detached"), Vd("Volume2")) };
Assert(ClusterStepRules.StorageWaitChecks(broken).Contains("storage_jobs") && !ClusterStepRules.StorageWaitChecks(broken).Contains("virtual_disks"),
    "C9-15: a virtual disk Unhealthy: its check never waits (the run stops)");
var vdWait = ClusterRunPlanner.Evaluate(syncing, Req("S2N2"), "S2N2");
ClusterStepRules.MarkStorageWaits(vdWait, syncing);
Assert(Step(vdWait, RunSteps.Precheck).Checks.Where(c => c.Ok == false).All(c => c.Wait == true)
    && Step(vdWait, RunSteps.Precheck).Checks.Where(c => c.Ok != false).All(c => c.Wait == null),
    "C9-15: a resync before the drain: every failed check waits, the passed ones carry no mark");

// === round 10, Q1: the Health Service's faults (MSFT_StorageDiagnoseResult.PerceivedSeverity, both doc pages) ===
HealthFaultItem Fault(int? severity, string type = "Microsoft.Health.FaultType.Volume.Capacity") =>
    new(type, "{f1}", severity, MsftStorageDiagnoseResult.PerceivedSeverity.Name(severity), MsftStorageDiagnoseResult.PerceivedSeverity.Blocks(severity),
        "The volume is running out of available space.", "Volume1", null, new() { "Expand the volume." });
ClusterSnapshot WithFaults(params HealthFaultItem[] faults) => S2d(s => s with { Faults = SnapshotPart<HealthFaultItem>.Of(faults) });
// the faults page's own example: a capacity fault, PerceivedSeverity 5 ("Warning" there, "Major" on the class page) - shown
var capacity = ClusterRunPlanner.Evaluate(WithFaults(Fault(5)), Req("S2N2"), "S2N2");
Assert(Check(capacity, RunSteps.Precheck, "health_faults") is { Ok: true } cap && cap.Value.StartsWith("1 fault, not blocking: Major / Warning: Microsoft.Health.FaultType.Volume.Capacity (Volume1)")
    && capacity.StopStep == null, $"Q1: the faults page's example (capacity, 5): shown, the run goes on ({Check(capacity, RunSteps.Precheck, "health_faults").Value})");
foreach (var sev in new[] { 2, 3, 4, 5 })
    Assert(ClusterStepRules.HealthFaults(WithFaults(Fault(sev)))!.Ok == true, $"Q1: severity {sev} (Information/Warning/Minor/Major) is shown, not blocking");
foreach (var sev in new int?[] { 6, 7, 0, 1, 8, 65535, null })
{
    var plan = ClusterRunPlanner.Evaluate(WithFaults(Fault(4), Fault(sev, "Microsoft.Health.FaultType.PhysicalDisk.FailedMedia")), Req("S2N2"), "S2N2");
    Assert(Stops(plan, "health_faults") && Check(plan, RunSteps.Precheck, "health_faults").Value.Contains("Microsoft.Health.FaultType.PhysicalDisk.FailedMedia")
        && plan.Steps.Any(st => st.Reason?.Contains("FailedMedia") == true),
        $"Q1: severity {sev?.ToString() ?? "not read"} (Critical/Error, Fatal, Unknown, undocumented): the run stops before the drain, the fault named");
}
Assert(Stops(ClusterRunPlanner.Evaluate(S2d(s => s with { Faults = SnapshotPart<HealthFaultItem>.Failed("Diagnose did not answer within 20 s") }), Req("S2N2"), "S2N2"), "health_faults")
    && Stops(ClusterRunPlanner.Evaluate(S2d(s => s with { Faults = null }), Req("S2N2"), "S2N2"), "health_faults"),
    "Q1: the faults not read (Diagnose failed, or an agent that does not read them): unknown - stop");
Assert(ClusterStepRules.HealthFaults(S2d(s => s with { S2d = false })) == null, "Q1: no S2D - no Health Service, no fault check");
var faultAfterDrain = ClusterRunPlanner.Evaluate(WithFaults(Fault(6)), Req("S2N2"), "S2N2");
Assert(Step(faultAfterDrain, RunSteps.Precheck).Checks.Any(c => c.Id == "health_faults" && c.Ok == false) && Check(faultAfterDrain, RunSteps.WaitHealthy, "now_health_faults").Ok == false,
    "Q1: the wait after the restart lists the faults (not done while a blocking one is there)");
// === round 10, Q2: performance history switched off - no ClusterPerformanceHistory disk in the SDDC Group ===
ClusterRoleItem SddcWithout(string owner, int groupState = 0, int healthState = 2) => Sddc(owner, groupState, healthState) with
    { Resources = Sddc(owner, groupState, healthState).Resources!.Where(r => r.Type != "Physical Disk").ToList() };
var noHistory = ClusterRunPlanner.Evaluate(S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(s.Roles.Items!.Select(r => r.Type == 123 ? SddcWithout("S2N3") : r).ToArray()) }), Req("S2N2"), "S2N2");
Assert(Check(noHistory, RunSteps.Precheck, "health_service") is { Ok: true } nh && nh.Value.EndsWith("(performance history off: no ClusterPerformanceHistory disk - information only)")
    && noHistory.StopStep == null, $"Q2: performance history off, group and Health Online: information, the run goes on ({Check(noHistory, RunSteps.Precheck, "health_service").Value})");
Assert(Stops(ClusterRunPlanner.Evaluate(S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(s.Roles.Items!.Select(r => r.Type == 123 ? SddcWithout("S2N3", healthState: 4) : r).ToArray()) }), Req("S2N2"), "S2N2"), "health_service")
    && Stops(ClusterRunPlanner.Evaluate(S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(s.Roles.Items!.Where(r => r.Type != 123).ToArray()) }), Req("S2N2"), "S2N2"), "health_service")
    && Stops(ClusterRunPlanner.Evaluate(S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(s.Roles.Items!.Select(r => r.Type == 123 ? r with { Resources = r.Resources!.Where(x => x.Type != "Health Service").ToList() } : r).ToArray()) }), Req("S2N2"), "S2N2"), "health_service"),
    "Q2: without the disk but Health Failed, no SDDC Group, or no Health resource: stop (health cannot be checked)");
Assert(Stops(ClusterRunPlanner.Evaluate(S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(s.Roles.Items!.Select(r => r.Type == 123 ? r with { Resources = r.Resources!.Select(x => x.Type == "Physical Disk" ? x with { State = 4, StateName = "Failed" } : x).ToList() } : r).ToArray()) }), Req("S2N2"), "S2N2"), "health_service"),
    "Q2: the performance history disk there but Failed: stop as before (C8-8)");
// === round 10, Q3: the SDDC Group or its resources Pending / Online pending - the server waits (marked Wait) ===
ClusterSnapshot SddcAs(int groupState, int healthState) => S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(s.Roles.Items!.Select(r => r.Type == 123 ? Sddc("S2N3", groupState, healthState) : r).ToArray()) });
foreach (var (group, health, waits) in new[] { (4, 2, true), (0, 128, true), (0, 129, true), (4, 129, true), (0, 130, false), (0, 4, false), (0, 3, false), (2, 2, false), (1, 2, false), (3, 129, false) })
{
    var snap = SddcAs(group, health);
    var plan = ClusterRunPlanner.Evaluate(snap, Req("S2N2"), "S2N2");
    ClusterStepRules.MarkStorageWaits(plan, snap);
    var check = Check(plan, RunSteps.Precheck, "health_service");
    Assert(ClusterStepRules.HealthServicePendingOnly(snap) == waits && check.Ok == false && (check.Wait == true) == waits
        && (Check(plan, RunSteps.WaitHealthy, "now_health_service").Wait == true) == waits,
        $"Q3: SDDC Group {group}, Health {health}: {(waits ? "on its way Online - marked to wait" : "no wait - stop")} ({check.Value})");
}
Assert(!ClusterStepRules.HealthServicePendingOnly(S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(s.Roles.Items!.Select(r => r.Type == 123 ? Sddc("S2N3", 4) with { Resources = null } : r).ToArray()) })),
    "Q3: resources not read: no wait");
// the drain looks at every role of the node: one that is Pending does not stop the run, the server waits
var movedJustNow = S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(s.Roles.Items!.Select(r => !r.IsCore ? r with { State = 4, StateName = "Pending" } : r).ToArray()) });
var movedPlan = ClusterRunPlanner.Evaluate(movedJustNow, Req("S2N1"), "S2N1");
ClusterStepRules.MarkStorageWaits(movedPlan, movedJustNow);
Assert(movedPlan.Steps.SelectMany(step => step.Checks).Where(c => c.Id.StartsWith("role_state:") && c.Ok == false).ToList() is { Count: > 0 } pendingNow
    && pendingNow.All(c => c.Wait == true), "a role Pending: the server waits");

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
Assert(Stops(warnDisk, "pool_disks") && Check(warnDisk, RunSteps.Precheck, "pool_disks").Value == "18 disks, 1 not Healthy, 0 not OK", "a pool disk not healthy: stop");
Assert(Step(warnDisk, RunSteps.Precheck).Action.StartsWith("would check the cluster before touching S2N2: 1 of ")
    && Step(warnDisk, RunSteps.Precheck).Action.Contains("checks failed - Every pool disk is Healthy and OK: 18 disks, 1 not Healthy"), "C2: the line names the failing check");
var unread = ClusterRunPlanner.Evaluate(S2d(s => s with { VirtualDisks = SnapshotPart<VirtualDiskItem>.Failed("timed out after 20 s") }), Req("S2N2"), "S2N2");
Assert(Stops(unread, "parts_read") && Check(unread, RunSteps.Precheck, "parts_read").Value.Contains("virtual disks: timed out after 20 s"),
    "a part not read: stop, never healthy");
// C8-3: the parts read are words, each coded (the run page shows them in the reader's language), never the part's ID
var allRead = Check(ClusterRunPlanner.Evaluate(S2d(s => s), Req("S2N2"), "S2N2"), RunSteps.Precheck, "parts_read").Value;
Assert(allRead == "nodes, roles, virtual disks, storage pools, physical disks, storage jobs read"
    && ClusterRunPlanner.PartName("virtualDisks").Node!.ToJsonString().Contains("\"part.virtual_disks\""), "C8-3: the parts read in words, coded: " + allRead);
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
    SnapshotPart<ClusterRoleItem>.Of(Role("Cluster Group", "FSN2", null, 1, true), Role("FS-DATA", owner, new[] { "FSN1", "FSN2" }, 100))) { Local = Local() };
var fs1 = ClusterRunPlanner.Evaluate(Fs("FSN1"), Req("FSN1", true, FsId), "FSN1");
Assert(fs1.StopStep == null && Check(fs1, RunSteps.Precheck, "storage").Ok == null, "file server cluster: no storage checks, nothing stops");
Assert(Step(fs1, RunSteps.MaintenanceOn).Decision == RunDecisions.Skip && Step(fs1, RunSteps.MaintenanceOff).Decision == RunDecisions.Skip
    && Step(fs1, RunSteps.MaintenanceOn).Reason == "the cluster has no S2D", "no S2D: the storage steps are skipped");
Assert(Step(fs1, RunSteps.Drain).Details!.Single() == "role FS-DATA -> FSN2 (preferred owners: FSN1, FSN2) [File Server: failover: SMB clients reconnect after a short outage (continuously available shares: transparent)]", "drain: the file server role to node 2");
Assert(Step(fs1, RunSteps.Failback).Details!.Single() == "role FS-DATA would move back to FSN1", "the role's affinity: back to node 1");
Assert(Step(fs1, RunSteps.WaitHealthy).Action == "would wait until the cluster is healthy (up to 60 min): every node Up (no storage: the cluster has no S2D)",
    "C4: no S2D - the wait names its own condition, no repair");
var fsCore = ClusterRunPlanner.Evaluate(Fs("FSN1"), Req("FSN2", false, FsId), "FSN2");
Assert(Step(fsCore, RunSteps.Failback).Details!.SequenceEqual(new[] { "core group Cluster Group would move back to FSN2" })
    && Step(fsCore, RunSteps.Failback).Command == "Move-ClusterGroup -Name 'Cluster Group' -Node 'FSN2'", "file server cluster: the core group drained from node 2 goes back to it");
var fs2 = ClusterRunPlanner.Evaluate(Fs("FSN2"), Req("FSN2", false, FsId), "FSN2");
Assert(Step(fs2, RunSteps.Rebalance).Command == "Move-ClusterGroup -Name 'FS-DATA' -Node 'FSN1'"
    && Step(fs2, RunSteps.Rebalance).Details!.Single() == "role FS-DATA would move from FSN2 to its first preferred owner FSN1",
    "the role off its preferred owner: moved to node 1 (Move-ClusterGroup)");
Assert(Step(fs2, RunSteps.WaitHealthy).Checks.Select(c => c.Id).SequenceEqual(new[] { "now_nodes_up" }), "no S2D: the wait is for the nodes only");

// === a cluster without S2D and without preferred owners ===
var gen = new ClusterSnapshot(null, "GENCLU", false, SnapshotPart<ClusterNodeItem>.Of(Node("GN1"), Node("GN2"), Node("GN3")),
    SnapshotPart<ClusterRoleItem>.Of(Role("APP", "GN1", Array.Empty<string>(), 107))) { Local = Local() };
var g1 = ClusterRunPlanner.Evaluate(gen, Req("GN1", false, null), "GN1");
Assert(g1.StopStep == null && Step(g1, RunSteps.Drain).Details!.Single() == "role APP -> the cluster picks between GN2 and GN3 (no preferred owners) [Generic Application: failover: offline on this node, online on the other - a short outage (the application restarts)]",
    "no preferred owners: the cluster chooses");
Assert(Step(g1, RunSteps.Rebalance).Decision == RunDecisions.Skip, "no preferred owners: nothing to rebalance");
var single = ClusterRunPlanner.Evaluate(gen with { Nodes = SnapshotPart<ClusterNodeItem>.Of(Node("GN1"), Node("GN2", 1), Node("GN3", 1)) }, Req("GN1", false, null), "GN1");
Assert(single.StopStep == RunSteps.Precheck, "the only node Up: stop already at the checks");
Assert(ClusterRunPlanner.Q("it's") == "'it''s'", "names quoted for PowerShell");

// C3: the install line names the updates the server would hand out, or none
var withUpdates = ClusterRunPlanner.Evaluate(S2d(), Req("S2N2") with { Updates = new() { "KB5050001", "KB5050002" } }, "S2N2");
Assert(Step(withUpdates, RunSteps.Install).Action == "would install 2 approved updates on S2N2: KB5050001, KB5050002 (the installation itself never restarts)"
    && Step(withUpdates, RunSteps.Install).Decision == RunDecisions.WouldDo, "C3: install - the count and the KB numbers");
var noUpdates = ClusterRunPlanner.Evaluate(S2d(), Req("S2N2") with { Updates = new() }, "S2N2");
Assert(ClusterRunPlanner.Install("S2N2", new(), Local()).Action == "would install no update on S2N2: none (no approved update is pending on it)"
    && Step(noUpdates, RunSteps.Install) is { Action: "skipped - not touched", Decision: RunDecisions.Skip },
    "C3: install - none (C4-2: on a node with no restart pending the step reads \"skipped - not touched\")");
var payloadUpdates = ClusterPretendExecutor.Run(JsonSerializer.Serialize(new { runId = "r", mode = "pretend", node = "S2N2", clusterId = S2dId,
    updates = new object[] { "KB5050001", 7, "KB5050001", "" } }), new FakeReader(new ClusterReadResult(S2d(), "S2N2", null, 1, 1)), (_, _) => { }, null);
Assert(Step(payloadUpdates, RunSteps.Install).Details!.SequenceEqual(new[] { "KB5050001" }), "the payload's update list: strings only, once each");

// === round 2: CSVs, PowerShell lockdown, VMs unknown, failback per role ===
var withCsv = ClusterRunPlanner.Evaluate(S2d(s => s with { Csvs = SnapshotPart<ClusterCsvItem>.Of(
    new ClusterCsvItem("C:\\ClusterStorage\\Volume1", "Volume1", 0, "No faults", 0, "S2N2", 2, "Online", "Cluster Virtual Disk (Volume1)"),
    new ClusterCsvItem("C:\\ClusterStorage\\Volume2", "Volume2", 0, "No faults", 0, "S2N1", 2, "Online", "Cluster Virtual Disk (Volume2)")) }), Req("S2N2"), "S2N2");
Assert(Step(withCsv, RunSteps.Drain).Action.EndsWith("; CSV ownership Cluster Virtual Disk (Volume1) -> the cluster picks between S2N1 and S2N3")
    && Check(withCsv, RunSteps.Drain, "csv_owner").Value == "Cluster Virtual Disk (Volume1)", "C9: the CSV the node owns moves with the drain - shown in the plan");
// Q5 (round 10): documented values only - the language mode the run's PowerShell gets and AppLocker's effective policy
// XML; fixtures of both outputs as the read script prints them (NodeLocal.PolicyReadScript)
const string NoAppLocker = "<AppLockerPolicy Version=\"1\" />";
string PolicyOut(string mode, string xml) => $"{NodeLocal.PolicyModeMarker}{mode}\r\n{NodeLocal.PolicyXmlMarker}\r\n{xml}\r\n";
string AppLockerXml(string scriptMode) => "<AppLockerPolicy Version=\"1\"><RuleCollection Type=\"Exe\" EnforcementMode=\"Enabled\"><FilePathRule Id=\"a\" Name=\"x\" " +
    "Description=\"\" UserOrGroupSid=\"S-1-1-0\" Action=\"Allow\"><Conditions><FilePathCondition Path=\"%WINDIR%\\*\" /></Conditions></FilePathRule></RuleCollection>" +
    $"<RuleCollection Type=\"Script\" EnforcementMode=\"{scriptMode}\"><FilePathRule Id=\"b\" Name=\"y\" Description=\"\" UserOrGroupSid=\"S-1-1-0\" Action=\"Allow\">" +
    "<Conditions><FilePathCondition Path=\"%PROGRAMFILES%\\*\" /></Conditions></FilePathRule></RuleCollection></AppLockerPolicy>";
PowerShellPolicy PolicyFrom(string stdout, string stderr = "", int exit = 0, int? wdac = null)
{
    var (mode, xml, error) = NodeLocal.ParsePolicyRead(stdout, stderr, exit);
    return NodeLocal.Policy(new NodeLocalInput { PolicyRead = mode != null && xml != null, LanguageMode = mode, AppLockerXml = xml, PolicyError = error, UserModeCodeIntegrity = wdac });
}
var fullPs = PolicyFrom(PolicyOut("FullLanguage", NoAppLocker));
Assert(fullPs is { Locked: false, LanguageMode: "FullLanguage", AppLockerScript: "NotConfigured" }
    && fullPs.Reason == "full language mode: PowerShell runs in FullLanguage, no enforced AppLocker script rules, no enforced WDAC user-mode policy",
    $"Q5: FullLanguage and no AppLocker policy: not locked ({fullPs.Reason})");
var clm = PolicyFrom(PolicyOut("ConstrainedLanguage", AppLockerXml("Enabled")));
var locked = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = new NodeLocalReport { TotalMb = 1, FreeMb = 1, Vms = new(), Policy = clm } }), Req("S2N2"), "S2N2");
Assert(clm.Locked == true && Stops(locked, "powershell_language")
    && Check(locked, RunSteps.Precheck, "powershell_language").Value == "PowerShell runs in ConstrainedLanguage; AppLocker script rules are enforced (PowerShell runs commands in constrained language mode)",
    $"Q5: ConstrainedLanguage through AppLocker Script Enabled - the run refuses with both reasons ({clm.Reason})");
var audit = PolicyFrom(PolicyOut("FullLanguage", AppLockerXml("AuditOnly")));
var notConfigured = PolicyFrom(PolicyOut("FullLanguage", AppLockerXml("NotConfigured")));
var enforcedButFull = PolicyFrom(PolicyOut("FullLanguage", AppLockerXml("Enabled")));
var wdac = PolicyFrom(PolicyOut("ConstrainedLanguage", NoAppLocker), wdac: 2);
var wdacAudit = PolicyFrom(PolicyOut("FullLanguage", NoAppLocker), wdac: 1);
Assert(audit.Locked == false && notConfigured.Locked == false && wdacAudit.Locked == false,
    "Q5: AppLocker Script AuditOnly / NotConfigured and WDAC audit (1) do not lock");
Assert(enforcedButFull.Locked == true && wdac is { Locked: true } && wdac.Reason.Contains("PowerShell runs in ConstrainedLanguage") && wdac.Reason.Contains("Windows Defender Application Control"),
    "Q5: AppLocker Script Enabled locks even if this read saw FullLanguage; WDAC enforced (2) locks");
foreach (var (what, policy) in new (string, PowerShellPolicy)[]
{
    ("an undocumented language mode", PolicyFrom(PolicyOut("FullLanguag3", NoAppLocker))),
    ("an undocumented EnforcementMode", PolicyFrom(PolicyOut("FullLanguage", AppLockerXml("Enforce")))),
    ("a Script collection without EnforcementMode", PolicyFrom(PolicyOut("FullLanguage", "<AppLockerPolicy Version=\"1\"><RuleCollection Type=\"Script\" /></AppLockerPolicy>"))),
    ("XML that does not parse", PolicyFrom(PolicyOut("FullLanguage", "<AppLockerPolicy"))),
    ("another XML", PolicyFrom(PolicyOut("FullLanguage", "<Other />"))),
    ("Get-AppLockerPolicy failed", PolicyFrom($"{NodeLocal.PolicyModeMarker}FullLanguage\r\n{NodeLocal.PolicyAppLockerErrorMarker}The AppLocker policy could not be read\r\n")),
    ("no language mode (RestrictedLanguage/NoLanguage: the read fails)", PolicyFrom("", "The term '$ExecutionContext' is not allowed in restricted language mode", 1)),
    ("nothing printed", PolicyFrom("", "", -1)),
})
    Assert(policy.Locked == null, $"Q5: {what}: unknown - the run refuses ({policy.Reason})");
Assert(PolicyFrom("", "boom", 1).Reason == "not read: language mode not read (exit 1): boom", "Q5: not read says why");
var notRead = NodeLocal.Policy(new NodeLocalInput { PolicyRead = false, PolicyError = "access denied" });
Assert(notRead.Locked == null, "C11: not read is unknown");
Assert(NodeLocal.PolicyReadScript.Contains("$ExecutionContext.SessionState.LanguageMode") && NodeLocal.PolicyReadScript.Contains("Get-AppLockerPolicy -Effective -Xml")
    && !NodeLocal.PolicyReadScript.Contains("PSLockdownPolicy") && !NodeLocal.PolicyReadScript.Contains("SrpV2"),
    "Q5: the read script reads the language mode and the effective AppLocker XML - no __PSLockdownPolicy, no SrpV2 registry");
foreach (var verb in new[] { "Set-", "New-", "Remove-", "Invoke-", "Start-", "Stop-", "Enable-", "Disable-" })
    Assert(!NodeLocal.PolicyReadScript.Contains(verb, StringComparison.OrdinalIgnoreCase), $"Q5: the policy read changes nothing ({verb})");
var noLocal = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = null }), Req("S2N2"), "S2N2");
Assert(Stops(noLocal, "powershell_language") && Check(noLocal, RunSteps.Precheck, "node_memory").Ok == false, "node values not read: stop (unknown is never fine)");
var vmUnknown = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = Local(Vm("VM1", 8192) with { NeededMb = null }) }), Req("S2N2"), "S2N2");
Assert(Stops(vmUnknown, "node_memory"), "a VM whose memory is unknown: stop");

// failback, S2D-like: VMs and the cluster's own groups drained from the node all go back; one that cannot: stop
ClusterResourceItem Res(string name, params string[] owners) => new(name, "Virtual Machine", 2, "Online") { PossibleOwners = owners.ToList() };
var sddc = S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(
    Role("Cluster Group", "S2N3", null, 1, true, new() { Res("Cluster Name", "S2N1", "S2N2", "S2N3") }),
    // as the lab read it: GroupType 123, a core group (C9-4: the type is pinned, not 9999)
    Role("SDDC Group", "S2N3", null, 123, true, new() { Res("SDDC Management", "S2N1", "S2N2", "S2N3") with { Type = "SDDC Management" },
        Res("Health", "S2N1", "S2N2", "S2N3") with { Type = "Health Service" } }),
    Role("Available Storage", "S2N3", null, 2, true, new(), state: 1),
    Role("VM3", "S2N3", new[] { "S2N1", "S2N3" }, 111, false, new() { Res("Virtual Machine VM3", "S2N1", "S2N2", "S2N3") })) });
var back = ClusterRunPlanner.Evaluate(sddc, Req("S2N3", true), "S2N3");
Assert(Step(back, RunSteps.Failback).Decision == RunDecisions.WouldDo
    && Step(back, RunSteps.Failback).Details!.SequenceEqual(new[] { "core group Cluster Group would move back to S2N3", "core group SDDC Group would move back to S2N3",
        "core group Available Storage would move back to S2N3", "VM VM3 would move back to S2N3" }),
    "S2D-like: every role drained from the node goes back - core groups, SDDC Group, the VM; the offline Available Storage goes back offline");
var failedRole = ClusterRunPlanner.Evaluate(S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(Sddc("S2N1"), Role("VM1", "S2N2", new[] { "S2N2" }, state: 2)) }), Req("S2N2"), "S2N2");
Assert(Step(failedRole, RunSteps.Failback).Decision == RunDecisions.WouldStop && Step(failedRole, RunSteps.Failback).Reason.StartsWith("VM1 can go back: its state: Failed"),
    "a failed role cannot go back: stop with the reason");
var notOwner = ClusterRunPlanner.Evaluate(S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(Sddc("S2N1"),
    Role("VM1", "S2N2", new[] { "S2N2" }, 111, false, new() { Res("Virtual Machine VM1", "S2N1", "S2N3") })) }), Req("S2N2"), "S2N2");
Assert(Step(notOwner, RunSteps.Failback).Decision == RunDecisions.WouldStop
    && Step(notOwner, RunSteps.Failback).Reason.Contains("S2N2 not a possible owner of Virtual Machine VM1"), "the node not a possible owner: stop with the reason");
var ownersUnknown = ClusterRunPlanner.Evaluate(S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(Sddc("S2N1"),
    Role("VM1", "S2N2", new[] { "S2N2" }, 111, false, new() { new ClusterResourceItem("Virtual Machine VM1", "Virtual Machine", 2, "Online") })) }), Req("S2N2"), "S2N2");
Assert(Step(ownersUnknown, RunSteps.Failback).Decision == RunDecisions.WouldStop, "possible owners not read: stop (unknown is never fine)");
var states = new Dictionary<string, int?> { ["FS-DATA"] = 0, ["Cluster Group"] = 0 };
var fsAfter = ClusterRunPlanner.FailbackChecks(Fs("FSN2"), Fs("FSN2").Roles.Items!.ToList(), "FSN1", states);
Assert(fsAfter.All(c => c.Ok == true), "file-server-like: the file server role and the core group can go back");
var offlineNow = ClusterRunPlanner.FailbackChecks(Fs("FSN2"), new() { Role("FS-DATA", "FSN2", new[] { "FSN1" }, 100, state: 1) }, "FSN1", states);
Assert(offlineNow.Single(c => c.Id == "role_state:FS-DATA").Ok == false, "online before the drain, offline now: it cannot go back - stop");

// === this node's VMs and memory from the WMI answers (NodeLocal.Build) ===
const string G1 = "11111111-aaaa-4bbb-8ccc-000000000001", G2 = "11111111-aaaa-4bbb-8ccc-000000000002", G3 = "11111111-aaaa-4bbb-8ccc-000000000003";
Dictionary<string, object?> R(params (string Key, object? Value)[] values)
{
    var row = new Dictionary<string, object?>(StringComparer.OrdinalIgnoreCase);
    foreach (var (k, v) in values) row[k] = v;
    return row;
}
var nodeLocal = NodeLocal.Build(new NodeLocalInput
{
    ReadAt = new DateTimeOffset(2026, 12, 17, 9, 0, 0, TimeSpan.Zero),
    Os = WmiRows.Of(R(("TotalVisibleMemorySize", 268435456UL), ("FreePhysicalMemory", 134217728UL))),
    Vms = WmiRows.Of(R(("Name", "S2N2"), ("ElementName", "Hosting Computer System"), ("EnabledState", (ushort)2)),
                     R(("Name", G1), ("ElementName", "VMSTATIC"), ("EnabledState", (ushort)2)),
                     R(("Name", G2), ("ElementName", "VMDYN"), ("EnabledState", (ushort)2)),
                     R(("Name", G3), ("ElementName", "VMOFF"), ("EnabledState", (ushort)3))),
    MemorySettings = WmiRows.Of(R(("InstanceID", $"Microsoft:{G1}\\4764334d-e001-4176-82ee-5594ec9b530e"), ("VirtualQuantity", 16384UL), ("DynamicMemoryEnabled", false)),
                                R(("InstanceID", $"Microsoft:{G2}\\4764334d-e001-4176-82ee-5594ec9b530e"), ("VirtualQuantity", 4096UL), ("DynamicMemoryEnabled", true), ("Limit", 32768UL)),
                                R(("InstanceID", "Microsoft:99999999-aaaa-4bbb-8ccc-000000000009\\x"), ("VirtualQuantity", 65536UL)),
                                R(("InstanceID", $"Microsoft:{G3}\\4764334d-e001-4176-82ee-5594ec9b530e"), ("VirtualQuantity", 8192UL), ("DynamicMemoryEnabled", false))),
    Balancer = WmiRows.Of(R(("Name", "VMDYN"), ("PhysicalMemory", 12288UL))),
    PolicyRead = true, LanguageMode = "FullLanguage", AppLockerXml = NoAppLocker,
});
Assert(nodeLocal is { TotalMb: 262144, FreeMb: 131072 } && nodeLocal.Vms!.Select(v => v.Name).SequenceEqual(new[] { "VMDYN", "VMOFF", "VMSTATIC" }),
    "node values: memory in MB; the host's own Msvm_ComputerSystem (not a GUID) is no VM");
Assert(nodeLocal.Vms!.Single(v => v.Name == "VMSTATIC").NeededMb == 16384 && nodeLocal.Vms!.Single(v => v.Name == "VMDYN") is { NeededMb: 12288, AssignedMb: 12288, MaximumMb: 32768, Estimated: false }
       && nodeLocal.Vms!.Single(v => v.Name == "VMOFF") is { Running: false, NeededMb: 0 },
    "VM memory: static as configured, dynamic as assigned now, an off VM moves without memory; a checkpoint's settings are not mixed in");
var noBalancer = NodeLocal.Build(new NodeLocalInput { Os = WmiRows.Of(R(("TotalVisibleMemorySize", 1024UL), ("FreePhysicalMemory", 512UL))),
    Vms = WmiRows.Of(R(("Name", G2), ("ElementName", "VMDYN"), ("EnabledState", (ushort)2))),
    MemorySettings = WmiRows.Of(R(("InstanceID", $"Microsoft:{G2}\\x"), ("VirtualQuantity", 4096UL), ("DynamicMemoryEnabled", true))) });
Assert(noBalancer.Vms!.Single() is { NeededMb: 4096, Estimated: true }, "dynamic memory without the assigned value: the startup memory, marked as an estimate");
var noSettings = NodeLocal.Build(new NodeLocalInput { Vms = WmiRows.Of(R(("Name", G1), ("EnabledState", (ushort)2))), MemorySettings = WmiRows.Failed("access denied") });
Assert(noSettings.Vms == null && noSettings.VmsError!.Contains("access denied") && noSettings.FreeMb == null && noSettings.Policy.Locked == null,
    "VM memory, node memory and policy not read: unknown with the reason, never zero");
// C9-4: VM states by the documented codes (Msvm_ComputerSystem.EnabledState) - a VM Starting (10) needs its memory (round 8
// counted it as off), a saved one (32769) does not, an undocumented state counts as running (fail safe)
var vmStates = NodeLocal.Build(new NodeLocalInput { Os = WmiRows.Of(R(("TotalVisibleMemorySize", 1024UL), ("FreePhysicalMemory", 512UL))),
    Vms = WmiRows.Of(R(("Name", G1), ("ElementName", "VMSTARTING"), ("EnabledState", (ushort)10)),
                     R(("Name", G2), ("ElementName", "VMSAVED"), ("EnabledState", (ushort)32769)),
                     R(("Name", G3), ("ElementName", "VMODD"), ("EnabledState", (ushort)32776))),
    MemorySettings = WmiRows.Of(R(("InstanceID", $"Microsoft:{G1}\\x"), ("VirtualQuantity", 8192UL), ("DynamicMemoryEnabled", false)),
                                R(("InstanceID", $"Microsoft:{G2}\\x"), ("VirtualQuantity", 8192UL), ("DynamicMemoryEnabled", false)),
                                R(("InstanceID", $"Microsoft:{G3}\\x"), ("VirtualQuantity", 2048UL), ("DynamicMemoryEnabled", false))) });
Assert(vmStates.Vms!.Single(v => v.Name == "VMSTARTING") is { Running: true, NeededMb: 8192, StateName: "Starting" }
       && vmStates.Vms!.Single(v => v.Name == "VMSAVED") is { Running: false, NeededMb: 0, StateName: "Saved" }
       && vmStates.Vms!.Single(v => v.Name == "VMODD") is { Running: true, NeededMb: 2048, StateName: "Unknown (32776)" },
    "VM states by the documented codes: Starting needs its memory, Saved none, an undocumented state counts as running");
var noHyperV = NodeLocal.Build(new NodeLocalInput { Os = WmiRows.Of(R(("TotalVisibleMemorySize", 1024UL), ("FreePhysicalMemory", 512UL))) });
Assert(noHyperV.Vms != null && noHyperV.Vms.Count == 0, "no Hyper-V on the node: no VM (not unknown)");

// === the executor: payload, reader, report, log ===
var reader = new FakeReader(new ClusterReadResult(S2d(), "S2N2", null, 840, 35));
var payload = JsonSerializer.Serialize(new { runId = "run-7", mode = "pretend", node = "S2N2", clusterId = S2dId, position = 2, count = 3, last = false });
var lines = new List<string>();
var report = ClusterPretendExecutor.Run(payload, reader, (l, t) => lines.Add($"{l} {t}"), "0.12.1.0");
Assert(report.Local != null && lines.Any(l => l.Contains("node values - memory 131072 of 262144 MB free; 1 VM: VM1 Running needs 8192 MB, stop action unknown; PowerShell: full language mode")),
    "the executor: the node's own values in the report and the log");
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
Assert(Step(wmiPlan, RunSteps.Drain).Details!.Single() == "VM VMA -> S2N2 (preferred owners: S2N1, S2N2) [VM: live migration: the VM keeps running]", "drain prediction from the WMI answers");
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
    "Cluster/Run/ClusterRunModel.cs", "Cluster/Run/ClusterSnapshot.cs", "Cluster/Run/ClusterRunPlanner.cs", "Cluster/Run/ClusterStepRules.cs",
    "Cluster/Run/ClusterPretendExecutor.cs", "Cluster/Run/WmiClusterReader.cs", "Cluster/ClusterInventoryProbe.cs", "Cluster/ClusterProbe.cs",
};
var forbiddenApis = new[] { "Process.Start", "ProcessStartInfo", "InvokeMethod", "SystemRestart", "RestartCall", ".Put(", "SetValue(",
    "CreateSubKey", "DeleteValue", "File.Write", "File.Delete", "PowerShell.Create", "ClusterActions", "ClusterStepExecutor", "ExitWindowsEx",
    "InitiateShutdown", "InitiateSystemShutdown", "DllImport", "LibraryImport" };
// C5-4: the read's one native file: GetCurrentThread and GetThreadTimes only (reading the thread's CPU time), nothing else
var threadCpu = File.ReadAllText(Path.Combine(root, "src/OctofleetAgent.Service/Cluster/ThreadCpu.cs"));
var natives = System.Text.RegularExpressions.Regex.Matches(threadCpu, @"static extern \w+ (\w+)\(").Select(m => m.Groups[1].Value).ToList();
Assert(natives.SequenceEqual(new[] { "GetCurrentThread", "GetThreadTimes" })
    && System.Text.RegularExpressions.Regex.Matches(threadCpu, "DllImport").Count == 2
    && forbiddenApis.Where(a => a is not ("DllImport" or "LibraryImport")).All(a => !threadCpu.Contains(a, StringComparison.Ordinal)),
    $"C5-4: ThreadCpu.cs imports GetCurrentThread and GetThreadTimes only ({string.Join(", ", natives)})");
// Q5: the read's one process - ReadOnlyCalls.cs starts powershell.exe with the constant read script only (scanned above
// for changing verbs); no other changing API there
var readOnlyCalls = File.ReadAllText(Path.Combine(root, "src/OctofleetAgent.Service/Cluster/ReadOnlyCalls.cs"));
Assert(System.Text.RegularExpressions.Regex.Matches(readOnlyCalls, "ProcessStartInfo").Count == 1
    && System.Text.RegularExpressions.Regex.Matches(readOnlyCalls, "ProcessRunner.Run\\(").Count == 1
    && readOnlyCalls.Contains("FileName = \"powershell.exe\"") && readOnlyCalls.Contains("\"-Command\", NodeLocal.PolicyReadScript }")
    && forbiddenApis.Where(a => a is not ("ProcessStartInfo" or "InvokeMethod")).All(a => !readOnlyCalls.Contains(a, StringComparison.Ordinal))
    // Q1: one WMI method, Diagnose (documented as the read of the Health Service's current faults), without parameters
    && System.Text.RegularExpressions.Regex.Matches(readOnlyCalls, "InvokeMethod").Count == 1
    && readOnlyCalls.Contains("InvokeMethod(\"Diagnose\", null, null)", StringComparison.Ordinal),
    "Q5/Q1: ReadOnlyCalls.cs starts one powershell.exe with the constant policy read script and calls one WMI method, Diagnose - nothing else");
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
    SnapshotPart<StorageJobItem>.Of(), null, SnapshotPart<HealthFaultItem>.Of()) { Local = Local() };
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
Assert(bigJson.Length < 120_000 && Step(bigReport!, RunSteps.Rebalance).Details!.Last().StartsWith("... and "), $"the large report stays bounded ({bigJson.Length} chars; lists cut at {ClusterRunPlanner.MaxListed})");

// === round 3 ===
NodeLocalReport With(NodeLocalReport l, Action<NodeLocalReport> change) { change(l); return l; }
// R3-1: running VMs on the node that are no cluster role: never moved by a drain, they go down with the restart
VmItem LocalVm(string name, long mb, int stop) => Vm(name, mb) with { StopAction = stop, StopActionName = NodeLocal.StopActionName(stop) };
var withLocal = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = Local(Vm("VM3", 4096), LocalVm("wks-alpha-001", 4096, 3), LocalVm("srv-beta-001", 2048, 4),
    LocalVm("srv-gamma-001", 2048, 2), Vm("srv-off-001", 1024, running: false)) }), Req("S2N3"), "S2N3");
var dl = Step(withLocal, RunSteps.Drain);
Assert(dl.Details!.Contains("VM wks-alpha-001 (not a cluster role): not moved by the drain - goes down with the restart (stop action: save)")
    && dl.Details!.Contains("VM srv-beta-001 (not a cluster role): not moved by the drain - goes down with the restart (stop action: shut down)")
    && dl.Details!.Contains("VM srv-gamma-001 (not a cluster role): not moved by the drain - goes down with the restart (stop action: turn off)")
    && !dl.Details!.Any(d => d.Contains("srv-off-001")) && !dl.Details!.Any(d => d.StartsWith("VM VM3 (not")),
    "R3-1: the node's VMs that are no cluster role: not moved, down with the restart (stop action); the VM role and an off VM not listed");
Assert(Check(withLocal, RunSteps.Drain, "non_clustered_vms").Value == "srv-beta-001 (stop action: shut down), srv-gamma-001 (stop action: turn off), wks-alpha-001 (stop action: save)"
    && dl.Action.Contains("not moved (no cluster role), go down with the restart: srv-beta-001"), "R3-1: the check and the drain line name them with their stop action");
var byResource = ClusterRunPlanner.Evaluate(S2d(s => s with { Roles = SnapshotPart<ClusterRoleItem>.Of(
    Role("SCVMM vm-x Resources", "S2N2", new[] { "S2N2" }, 111, false, new() { new ClusterResourceItem("Virtual Machine vm-x", "Virtual Machine", 2, "Online") })),
    Local = Local(Vm("vm-x", 2048)) }), Req("S2N2"), "S2N2");
Assert(Check(byResource, RunSteps.Drain, "non_clustered_vms").Value == "none", "R3-1: a VM role found by its \"Virtual Machine <name>\" resource is clustered");

// R3-9: nothing to install and no restart pending: the node is not touched; restart only when a restart is pending
var none = ClusterRunPlanner.Evaluate(S2d(), Req("S2N2") with { Updates = new() }, "S2N2");
Assert(none.StopStep == null && none.Steps.Where(x => x.Step is not (RunSteps.Precheck or RunSteps.Rebalance)).All(x => x.Decision == RunDecisions.Skip
    && x.Reason == "nothing to install and no restart pending: not touched (no drain, no restart)" && x.Command == null)
    && Step(none, RunSteps.Precheck).Decision == RunDecisions.WouldDo, "R3-9: nothing to install, no restart pending: not touched (only the checks are read)");
Assert(none.Untouched == true && none.Steps.Where(x => x.Step is not (RunSteps.Precheck or RunSteps.Rebalance)).All(x => x.Action == "skipped - not touched")
    && !none.Steps.Any(x => x.Action.StartsWith("would drain", StringComparison.Ordinal) || x.Action.StartsWith("would restart", StringComparison.Ordinal)),
    "C4-2: a node not touched says so (Untouched) and no step reads \"would drain / would restart\"");
// C5-2: the precheck of a node that is not touched says what it is - checks only, never "before touching"
var nonePre = Step(none, RunSteps.Precheck);
Assert(nonePre.Action == $"checks only - the node is not touched: {nonePre.Checks.Count(c => c.Ok != null)} checks ok"
    && nonePre.Decision == RunDecisions.WouldDo && nonePre.Checks.Count(c => c.Ok != null) >= 14 && !nonePre.Action.Contains("before touching"),
    $"C5-2: untouched precheck: checks only ({nonePre.Action})");
var noneDown = ClusterRunPlanner.Evaluate(S2d(s => s with { Nodes = SnapshotPart<ClusterNodeItem>.Of(Node("S2N1"), Node("S2N2"), Node("S2N3", 1)) }),
    Req("S2N2") with { Updates = new() }, "S2N2");
Assert(Step(noneDown, RunSteps.Precheck).Action.StartsWith("checks only - the node is not touched: 1 of ", StringComparison.Ordinal)
    && noneDown.StopStep == RunSteps.Precheck, $"C5-2: a failing check on an untouched node still stops, with the checks-only line ({Step(noneDown, RunSteps.Precheck).Action})");
Assert(Step(ClusterRunPlanner.Evaluate(S2d(), Req("S2N2") with { Updates = new() { "KB5044281" } }, "S2N2"), RunSteps.Precheck).Action
    .StartsWith("would check the cluster before touching S2N2: ", StringComparison.Ordinal), "C5-2: a touched node keeps \"before touching\"");
Assert(ClusterRunPlanner.ChecksOnlyAction("something else", "S2N2") == "something else"
    && ClusterRunPlanner.ChecksOnlyAction("would check the cluster before touching S2N20: 3 checks ok", "S2N2") == "would check the cluster before touching S2N20: 3 checks ok",
    "C5-2: another text (or a longer node name) is kept as it is");
Assert(withKbsUntouched() == null, "C4-2: a node with something to install is not marked untouched");
bool? withKbsUntouched() => ClusterRunPlanner.Evaluate(S2d(), Req("S2N2") with { Updates = new() { "KB5044281" } }, "S2N2").Untouched;
Assert(ClusterRunPlanner.Evaluate(S2d(s => s with { Local = With(Local(Vm("VM1", 8192)), l => { l.RestartPending = true; }) }), Req("S2N2") with { Updates = new() }, "S2N2").Untouched == null,
    "C4-2: a restart-only node is touched (not marked untouched)");

// C4-4: a node without Hyper-V needs no memory for moves: info, ok - not "0 VM(s) ... free"
var noHv = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = With(Local(), l => { l.HyperV = false; l.FreeMb = 12595; l.TotalMb = 16384; }) }), Req("S2N2"), "S2N2");
Assert(Check(noHv, RunSteps.Precheck, "node_memory") is { Value: "no Hyper-V: memory not needed for moves", Ok: true }, "C4-4: no Hyper-V: memory not needed for moves (ok)");
var noHvNoMem = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = With(Local(), l => { l.HyperV = false; l.FreeMb = null; l.Vms = null; }) }), Req("S2N2"), "S2N2");
Assert(Check(noHvNoMem, RunSteps.Precheck, "node_memory").Ok == true, "C4-4: no Hyper-V and the memory not read: still not needed (no move needs it)");
var hvUnknown = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = With(Local(), l => { l.HyperV = null; l.Vms = null; l.VmsError = "denied"; }) }), Req("S2N2"), "S2N2");
Assert(Check(hvUnknown, RunSteps.Precheck, "node_memory").Ok == false, "C4-4: Hyper-V not known and VMs not read: still a stop (unknown is never fine)");
var restartOnly = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = With(Local(Vm("VM1", 8192)), l => { l.RestartPending = true; l.RestartReasons = new() { "Windows Update: RebootRequired" }; }) }),
    Req("S2N2") with { Updates = new() }, "S2N2");
Assert(restartOnly.StopStep == null && Step(restartOnly, RunSteps.Install).Decision == RunDecisions.Skip
    && Step(restartOnly, RunSteps.Install).Action.Contains("restart only, a restart is pending (Windows Update: RebootRequired)")
    && Step(restartOnly, RunSteps.Drain).Decision == RunDecisions.WouldDo && Step(restartOnly, RunSteps.Restart).Decision == RunDecisions.WouldDo,
    "R3-9: no update but a restart pending: restart only (drain, restart, the rest)");
var pendingUnknown = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = With(Local(Vm("VM1", 8192)), l => { l.RestartPending = null; }) }), Req("S2N2") with { Updates = new() }, "S2N2");
Assert(pendingUnknown.StopStep == RunSteps.Install && Check(pendingUnknown, RunSteps.Install, "restart_pending").Ok == false,
    "R3-9: nothing to install and a pending restart not read: a real run stops (unknown is never nothing to do)");
var withKbs = ClusterRunPlanner.Evaluate(S2d(), Req("S2N2") with { Updates = new() { "KB5044281" } }, "S2N2");
Assert(withKbs.StopStep == null && Step(withKbs, RunSteps.Drain).Decision == RunDecisions.WouldDo, "R3-9: something to install: every step as before");

// R3-10: the cluster's own groups that are offline are named, with what it means
var avail = Role("Available Storage", "S2N1", null, 2, true, new(), 1);
Assert(ClusterRunPlanner.RolesOnline(new() { Role("VM1", "S2N2", null), avail }) == "all online; Available Storage offline - holds no disk, normal",
    "R3-10: all online; Available Storage offline - holds no disk, normal");
Assert(ClusterRunPlanner.RolesOnline(new() { Role("VM1", "S2N2", null, state: 1), Role("Available Storage", "S2N1", null, 2, true,
        new() { new ClusterResourceItem("Cluster Disk 1", "Physical Disk", 3, "Offline") }, 1) })
    == "VM1 Offline; Available Storage Offline (the cluster's own group)", "R3-10: a role offline, and Available Storage with a disk offline: not called normal");

// R3-11: the node's culture never formats a value (a node set to German writes "11,5")
var culture = CultureInfo.CurrentCulture;
CultureInfo.CurrentCulture = CultureInfo.GetCultureInfo("de-DE");
CultureInfo.CurrentUICulture = CultureInfo.GetCultureInfo("de-DE");
try
{
    var de = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = With(Local(Vm("VM1", 11776)), l => { l.FreeMb = 11776; l.TotalMb = 16384; }) }), Req("S2N2"), "S2N2");
    var json = JsonSerializer.Serialize(de);
    Assert(Check(de, RunSteps.Precheck, "node_memory").Value == "1 VM, 1 running, needing 11.5 GB; 11.5 GB of 16 GB free"
        && Step(de, RunSteps.Drain).Details![0].Contains("VM1, 11.5 GB ->"), "R3-11: under de-DE the values keep the point: 11.5 GB, never 11,5");
    var deLines = new List<string>();
    ClusterPretendExecutor.Run(JsonSerializer.Serialize(new { runId = "run-de", mode = "pretend", node = "S2N2", clusterId = S2dId }),
        new FakeReader(new ClusterReadResult(S2d(s => s with { Local = Local(Vm("VM1", 123456)) }), "S2N2", null, 1, 1)), (l, t) => deLines.Add(t), "0.12.1.0");
    Assert(deLines.Any(l => l.Contains("needs 123456 MB")) && !deLines.Any(l => System.Text.RegularExpressions.Regex.IsMatch(l, @"\d,\d")),
        "R3-11: under de-DE the log has no decimal or group comma");
    var reg = NodeLocal.Build(new NodeLocalInput { Os = WmiRows.Of(new Dictionary<string, object?> { ["TotalVisibleMemorySize"] = 16777216L, ["FreePhysicalMemory"] = 12058624L }),
        Registry = new NodeRegistry { CurrentBuildNumber = "20348", Ubr = 2849 } });
    Assert(reg.Build == "20348.2849" && reg.FreeMb == 11776, "R3-11: the build under de-DE: 20348.2849");
}
finally
{
    CultureInfo.CurrentCulture = culture;
    CultureInfo.CurrentUICulture = culture;
}

// R3-12: "Move roles back" says where they go and why (and that it clears the next node)
var fsBack = ClusterRunPlanner.Evaluate(Fs("FSN2") with { Roles = SnapshotPart<ClusterRoleItem>.Of(Role("Available Storage", "FSN2", null, 2, true, new(), 1),
    Role("Cluster Group", "FSN2", null, 1, true)) }, Req("FSN2", false, FsId) with { Next = "FSN1" }, "FSN2");
Assert(Step(fsBack, RunSteps.Failback).Action == "would move Available Storage, Cluster Group back to FSN2, where they ran before the run (also clears FSN1 for its turn)",
    "R3-12: move roles back - where they ran before the run, and it clears the next node");
var lastBack = ClusterRunPlanner.Evaluate(Fs("FSN1"), Req("FSN1", true, FsId), "FSN1");
Assert(Step(lastBack, RunSteps.Failback).Action == "would move FS-DATA back to FSN1, where they ran before the run", "R3-12: the last node: no next node to clear");

// R3-7 / C9-14 (lab 2026-12-20, Windows Server 2025): Get-ClusterGroup does not list the User Manager group at all - the
// lookup by Id there found nothing ("Cannot validate argument on parameter 'Name'"); WMI MoveToNewNode by its Id moves it
var um = Role("User Manager Group", "S2N2", null, 124, true) with { Id = "{1b2c3d4e-5f60-4718-9a2b-3c4d5e6f7081}" };
Assert(ClusterRunPlanner.Display(um) == "User Manager Group"
    && ClusterRunPlanner.MoveCommand(um, "S2N2") == "Invoke-CimMethod -InputObject (Get-CimInstance -Namespace root/MSCluster -ClassName MSCluster_ResourceGroup -Filter \"Id='1b2c3d4e-5f60-4718-9a2b-3c4d5e6f7081'\" -ErrorAction Stop) -MethodName MoveToNewNode -Arguments @{ NodeName = 'S2N2'; TimeOut = [uint32]120 }",
    "C9-14: User Manager Group shown by its name, moved by its Id with WMI MoveToNewNode (never Get-ClusterGroup)");
Assert(!ClusterRunPlanner.MoveCommand(um with { Id = "{x' or 1=1}" }, "S2N2").Contains("x' or"), "C9-14: a quote in the Id never leaves the WQL filter");
Assert(ClusterRunPlanner.MoveCommand(Role("SDDC Group", "S2N2", null, 123, true), "S2N1") == "Move-ClusterGroup -Name 'SDDC Group' -Node 'S2N1'",
    "R3-7: other groups by their name as before");

// R3-4: role types - how each moves; SQL AG and unknown types need an admin's OK
ClusterResourceItem RType(string type) => new($"{type} 1", type, 2, "Online");
Assert(RoleKinds.Of(Role("AG1", "N1", null, 9999, false, new() { RType("SQL Server Availability Group") })) is { Key: "sql_ag", NeedsOk: true }
    && RoleKinds.Of(Role("SQL1", "N1", null, 9999, false, new() { RType("SQL Server"), RType("SQL Server Agent") })) is { Key: "sql_fci", NeedsOk: false, Move: "failover" }
    && RoleKinds.Of(Role("SOFS1", "N1", null, 114)) is { Key: "sofs", Move: "transparent" }
    && RoleKinds.Of(Role("VMX", "N1", null, 111)) is { Key: "vm", Move: "live" }
    && RoleKinds.Of(Role("DHCP1", "N1", null, 102)) is { Key: "dhcp", Move: "failover" }
    && RoleKinds.Of(Role("X1", "N1", null, 130)) is { Key: "unknown", Label: "unknown (130)", NeedsOk: true }
    && RoleKinds.Of(Role("Cluster Group", "N1", null, 1, true)) is { Key: "cluster" },
    "R3-4: role kinds by group type and SQL resource types (AG, FCI, SOFS, VM, DHCP, unknown, core)");

// R3-5: an Exchange DAG is refused
var dag = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = With(Local(), l => { l.Exchange = true; l.AccessPoint = 0; }) }), Req("S2N2"), "S2N2");
Assert(Stops(dag, "exchange") && Check(dag, RunSteps.Precheck, "access_point").Ok == false
    && Check(dag, RunSteps.Precheck, "exchange").Value == "installed: this node is a DAG member", "R3-5: Exchange installed / no access point: the run stops");
var noAap = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = With(Local(), l => { l.AccessPoint = 0; }) }), Req("S2N2"), "S2N2");
Assert(Stops(noAap, "access_point"), "R3-5: a cluster without an administrative access point (as a DAG): stop");
var exUnknown = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = With(Local(), l => { l.Exchange = null; }) }), Req("S2N2"), "S2N2");
Assert(Stops(exUnknown, "exchange"), "R3-5: Exchange not read: stop (unknown is never fine)");

// R3-13: the update check's line in the plan: today's build, restart pending, the source
var uc = Step(withKbs, RunSteps.UpdateCheck);
Assert(uc.Decision == RunDecisions.WouldDo && uc.Action.StartsWith("would scan for updates on S2N2 (WSUS https://wsus.example.test:8531; ")
    && uc.Action.Contains("the build raised above 20348.2849, 1 installed update present (KB5044281), no approved update still pending, no restart pending")
    && uc.Checks.Single(c => c.Id == "build_now").Value == "20348.2849" && uc.Checks.Single(c => c.Id == "restart_pending_now").Value == "no",
    "R3-13: update check - scan source, build now, the KBs, nothing pending, no restart pending");
Assert(withKbs.Steps.Select(x => x.Step).SequenceEqual(RunSteps.All) && RunSteps.All.ToList().IndexOf(RunSteps.UpdateCheck) == RunSteps.All.ToList().IndexOf(RunSteps.WaitHealthy) + 1
    && RunSteps.All.ToList().IndexOf(RunSteps.Failback) == RunSteps.All.ToList().IndexOf(RunSteps.UpdateCheck) + 1, "R3-13: update check after the wait, before the roles move back");

// the node's values from the registry and WMI (NodeLocal)
var nl = NodeLocal.Build(new NodeLocalInput
{
    Os = WmiRows.Of(new Dictionary<string, object?> { ["TotalVisibleMemorySize"] = 4194304L, ["FreePhysicalMemory"] = 2097152L }),
    HyperV = true,
    Vms = WmiRows.Of(new Dictionary<string, object?> { ["Name"] = "11111111-2222-3333-4444-555555555555", ["ElementName"] = "wks-alpha-001", ["EnabledState"] = 2 }),
    MemorySettings = WmiRows.Of(new Dictionary<string, object?> { ["InstanceID"] = "Microsoft:11111111-2222-3333-4444-555555555555\\4764334d", ["VirtualQuantity"] = 4096L, ["DynamicMemoryEnabled"] = false }),
    VmSettings = WmiRows.Of(new Dictionary<string, object?> { ["InstanceID"] = "Microsoft:11111111-2222-3333-4444-555555555555", ["AutomaticShutdownAction"] = (ushort)3 },
        new Dictionary<string, object?> { ["InstanceID"] = "Microsoft:SNAP-1", ["AutomaticShutdownAction"] = (ushort)2 }),
    Registry = new NodeRegistry { CurrentBuildNumber = "17763", Ubr = 6532, WuRebootRequired = true, PendingRollups = new[] { "Package_for_RollupFix~x~amd64~~17763.6532.1.1" }, PendingFileRename = true, WuServer = "https://wsus.example.test:8531",
        UseWuServer = 1, AuOptions = 4, Exchange = false },
    AccessPoint = 1, PolicyRead = true,
});
Assert(nl.Vms!.Single().StopAction == 3 && nl.Vms!.Single().StopActionName == "save" && nl.HyperV == true && nl.Build == "17763.6532"
    && nl.RestartPending == true && nl.RestartReasons.Count == 2 && nl.UpdateSource == "WSUS https://wsus.example.test:8531"
    && nl.AutoInstall == true && nl.AutoUpdate!.StartsWith("AUOptions 4") && nl.Exchange == false && nl.AccessPoint == 1,
    "the node's values: stop action, Hyper-V, build, restart pending (WU), update source, automatic install, Exchange, access point");
var nl2 = NodeLocal.Build(new NodeLocalInput { Os = WmiRows.Failed("x"), Registry = new NodeRegistry { PendingFileRename = true, NoAutoUpdate = 1 } });
Assert(nl2.RestartPending == false && nl2.UpdateSource == "Windows Update" && nl2.AutoInstall == false && nl2.Build == null,
    "PendingFileRenameOperations alone is no pending restart; no WSUS: Windows Update; NoAutoUpdate: no automatic install");
var nl3 = NodeLocal.Build(new NodeLocalInput { Os = WmiRows.Failed("x"), RegistryError = "UnauthorizedAccessException: denied" });
Assert(nl3.RestartPending == null && nl3.Exchange == null && nl3.AutoInstall == null && nl3.UpdateSource == null, "the registry not read: every value unknown");

// a staged run compares them before it restarts a node: read and none is not the same as not read
Assert(nl.PendingRollups is ["Package_for_RollupFix~x~amd64~~17763.6532.1.1"] && nl2.PendingRollups == null && nl3.PendingRollups == null,
    "the cumulative update packages that wait for a restart; not read: null");
Assert(NodeLocal.Build(new NodeLocalInput { Os = WmiRows.Failed("x"), Registry = new NodeRegistry { PendingRollups = Array.Empty<string>() } }).PendingRollups is { Count: 0 },
    "read and no package pending: an empty list");

// C4-3: Windows counts CPU time in ticks of ~15.6 ms: below 16 ms is "<16 ms", never "0 ms"
Assert(CpuTime.Text(0) == "<16 ms" && CpuTime.Text(15.625) == "<16 ms" && CpuTime.Text(15.99) == "<16 ms" && CpuTime.Text(16) == "16 ms"
    && CpuTime.Text(31.25) == "31 ms" && CpuTime.Text(296.4) == "296 ms", "C4-3: CPU below one tick: <16 ms; from 16 ms the value");
var cpuLines = new List<string>();
ClusterPretendExecutor.Run(JsonSerializer.Serialize(new { runId = "run-cpu", mode = "pretend", node = "S2N2", clusterId = S2dId }),
    new FakeReader(new ClusterReadResult(S2d(), "S2N2", null, 296, 0)), (l, t) => cpuLines.Add(t), "0.12.1.0");
Assert(cpuLines.Any(l => l.Contains("read in 296 ms (agent CPU <16 ms)")) && !cpuLines.Any(l => l.Contains("agent CPU 0 ms")),
    "C4-3: the agent's log line says agent CPU <16 ms on a 296 ms read");

// C5-4: each query's cost - the class only, rows, ms, its own thread's CPU - and their sum beside the process's CPU
Assert(QueryCosts.Name("SELECT * FROM MSCluster_Node") == "MSCluster_Node"
    && QueryCosts.Name("SELECT InstanceID, VirtualQuantity FROM Msvm_MemorySettingData") == "Msvm_MemorySettingData"
    && QueryCosts.Name("SELECT InstanceID FROM Msvm_VirtualSystemSettingData WHERE VirtualSystemType = 'Microsoft:Hyper-V:System:Realized'") == "Msvm_VirtualSystemSettingData"
    && QueryCosts.Name("REFERENCES OF {MSFT_StorageNode.ObjectId=\"{1}\\\\S2N2\"} WHERE ResultClass = MSFT_StorageNodeToPhysicalDisk") == "MSFT_StorageNodeToPhysicalDisk (references)"
    && QueryCosts.Name("odd") == "query", "C5-4: a query is named by its class, never by a path or value");
var costs = new List<QueryCost> { new("MSCluster_Node", 3, 12, 15.6, null), new("local Msvm_MemorySettingData", 412, 230, 187.5, null), new("MSFT_StorageJob", 0, 4, 0, null) };
Assert(QueryCosts.CpuSum(costs) is { } sum && Math.Abs(sum - 203.1) < 1e-9 && QueryCosts.CpuSum(costs.Append(new("x", 0, 1, null, "failed")).ToList()) == null
    && QueryCosts.CpuSum(new List<QueryCost>()) == null, "C5-4: the CPU sum, null when one query was not measured");
Assert(QueryCosts.Text(costs).StartsWith("local Msvm_MemorySettingData 412 rows 230 ms CPU 188 ms, MSCluster_Node 3 rows 12 ms CPU 16 ms", StringComparison.Ordinal),
    $"C5-4: the costliest query first ({QueryCosts.Text(costs)})");
// the collector: only the flow that started it collects - the inventory read on another flow is not mixed in
var mine = QueryCosts.Start();
QueryCosts.Add(new("MSCluster_Node", 3, 1, 0, null));
Task.Run(() => QueryCosts.Add(new("in a task of this flow", 1, 1, 0, null))).Wait();
var otherFlow = new Thread(() => QueryCosts.Add(new("another flow", 1, 1, 0, null)));
using (ExecutionContext.SuppressFlow())
    otherFlow.Start();
otherFlow.Join();
QueryCosts.Stop();
QueryCosts.Add(new("after the stop", 1, 1, 0, null));
Assert(mine.Select(c => c.Query).SequenceEqual(new[] { "MSCluster_Node", "in a task of this flow" }) && QueryCosts.Current == null,
    "C5-4: the collector takes this flow's queries only, and nothing after Stop");
var costLines = new List<string>();
var costReport = ClusterPretendExecutor.Run(JsonSerializer.Serialize(new { runId = "run-cost", mode = "pretend", node = "S2N2", clusterId = S2dId }),
    new FakeReader(new ClusterReadResult(S2d(), "S2N2", null, 359, 359) { Queries = costs, QueryCpuMs = 203.1 }), (l, t) => costLines.Add(t), "0.12.1.0");
Assert(costReport.QueryCpuMs == 203.1 && costReport.Queries!.Count == 3 && costReport.Queries[1] == new QueryCostReport("local Msvm_MemorySettingData", 412, 230, 187.5, null)
    && costReport.CpuMs == 359, "C5-4: the report carries each query's cost and their CPU sum beside the process's");
Assert(costLines.Any(l => l.Contains("read in 359 ms (agent CPU 359 ms, the read's own queries 203 ms)"))
    && costLines.Any(l => l.Contains("queries (3): local Msvm_MemorySettingData 412 rows 230 ms CPU 188 ms")),
    "C5-4: Cluster.log: the read's own CPU beside the process's, one line with the queries, costliest first");
var noCost = ClusterPretendExecutor.Run(JsonSerializer.Serialize(new { runId = "run-cost2", mode = "pretend", node = "S2N2", clusterId = S2dId }),
    new FakeReader(new ClusterReadResult(S2d(), "S2N2", null, 296, 0)), (_, _) => { }, "0.12.1.0");
Assert(noCost.QueryCpuMs == null && noCost.Queries == null,
    "C5-4: a read without costs (not measured) reports none - never 0");
var costJson = JsonSerializer.Serialize(costReport, new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase });
Assert(costJson.Contains("\"queryCpuMs\":203.1") && costJson.Contains("\"queries\":[{\"query\":\"MSCluster_Node\",\"rows\":3,\"ms\":12,\"cpuMs\":15.6"),
    "C5-4: the JSON names the server reads (queryCpuMs, queries)");

// C4-1: the Windows Update policy per value (Microsoft's "Configure Automatic Updates"): only AUOptions 4 installs by itself;
// no policy, 5 and unknown values are not known (never "ok", never a guess); the scheduled day/time and the restart switches with 4
foreach (var (nau, au, want, starts) in new (int?, int?, bool?, string)[]
{
    (null, null, null, "no AUOptions policy: the OS default applies"),
    (1, null, false, "NoAutoUpdate 1: automatic updates are off"),
    (1, 4, false, "NoAutoUpdate 1:"),
    (0, 3, false, "AUOptions 3: downloads by itself, notifies before install"),
    (2, null, null, "NoAutoUpdate 2: unknown value"),
    (null, 2, false, "AUOptions 2: notify before download and install"),
    (null, 3, false, "AUOptions 3:"),
    (null, 4, true, "AUOptions 4: installs by itself at the scheduled time (day not set (every day), time not set (03:00)), then restarts the node"),
    (null, 5, null, "AUOptions 5: the local admin chooses"),
    (null, 7, false, "AUOptions 7: downloads by itself, notifies before install and before restart"),
    (null, 1, null, "AUOptions 1: unknown value"),
    (null, 6, null, "AUOptions 6: unknown value"),
    (null, 9, null, "AUOptions 9: unknown value"),
    (null, -1, null, "AUOptions -1: unknown value"),
})
{
    var (auto, text) = NodeLocal.AutoUpdatePolicy(new NodeRegistry { NoAutoUpdate = nau, AuOptions = au });
    Assert(auto == want && text.StartsWith(starts, StringComparison.Ordinal) && !text.Contains("ok", StringComparison.OrdinalIgnoreCase)
        && !text.Contains("may install", StringComparison.Ordinal) && text.Length <= 256,
        $"C4-1: NoAutoUpdate {nau?.ToString(CultureInfo.InvariantCulture) ?? "-"}, AUOptions {au?.ToString(CultureInfo.InvariantCulture) ?? "-"} -> {want?.ToString() ?? "not known"}: {text}");
}
var (a4, t4) = NodeLocal.AutoUpdatePolicy(new NodeRegistry { AuOptions = 4, ScheduledInstallDay = 4, ScheduledInstallTime = 3, NoAutoRebootWithLoggedOnUsers = 1 });
Assert(a4 == true && t4 == "AUOptions 4: installs by itself at the scheduled time (Wednesday, 03:00), then restarts the node; NoAutoRebootWithLoggedOnUsers 1: not while a user is logged on",
    "C4-1: AUOptions 4 names the scheduled day and time and NoAutoRebootWithLoggedOnUsers: " + t4);
var (_, t4b) = NodeLocal.AutoUpdatePolicy(new NodeRegistry { AuOptions = 4, ScheduledInstallDay = 0, ScheduledInstallTime = 23, NoAutoRebootWithLoggedOnUsers = 1, AlwaysAutoRebootAtScheduledTime = 1 });
Assert(t4b.Contains("(every day, 23:00)") && t4b.EndsWith("AlwaysAutoRebootAtScheduledTime 1: restarts then even with users logged on") && t4b.Length <= 256,
    "C4-1: every day, 23:00 and AlwaysAutoRebootAtScheduledTime (" + t4b.Length.ToString(CultureInfo.InvariantCulture) + " chars, the inventory keeps 256)");
var (_, t4c) = NodeLocal.AutoUpdatePolicy(new NodeRegistry { AuOptions = 4, ScheduledInstallDay = 8, ScheduledInstallTime = 24 });
Assert(t4c.Contains("(unknown day 8, unknown time 24)"), "C4-1: an unknown day and time are named, not guessed: " + t4c);
var (_, t7) = NodeLocal.AutoUpdatePolicy(new NodeRegistry { AuOptions = 7, NoAutoRebootWithLoggedOnUsers = 1, ScheduledInstallDay = 1 });
Assert(!t7.Contains("NoAutoReboot") && !t7.Contains("Sunday"), "C4-1: the restart switches and the schedule only with AUOptions 4");

// R3-6: a read's time limit and duration with one decimal, invariant - "0.3 s", never "0 s" (also under de-DE)
var cultureBefore = CultureInfo.CurrentCulture;
CultureInfo.CurrentCulture = new CultureInfo("de-DE");
Assert(CpuTime.Seconds(TimeSpan.FromMilliseconds(300)) == "0.3 s" && CpuTime.Seconds(TimeSpan.FromSeconds(20)) == "20.0 s"
    && CpuTime.Seconds(TimeSpan.FromMilliseconds(90412)) == "90.4 s" && CpuTime.Seconds(TimeSpan.FromMilliseconds(-5)) == "0.0 s",
    "R3-6: durations: 0.3 s, 20.0 s, 90.4 s (de-DE: still a point)");
CultureInfo.CurrentCulture = cultureBefore;
var probeText = File.ReadAllText(Path.Combine(FindRepo(), "src/OctofleetAgent.Service/Cluster/ClusterInventoryProbe.cs"));
Assert(!probeText.Contains("TotalSeconds:0}") && Regex.Matches(probeText, @"timed out after \{CpuTime\.Seconds\(watch\.Elapsed\)\}").Count == 2
    && probeText.Contains("was used up after {CpuTime.Seconds(watch.Elapsed)}"),
    "R3-6: the probe's three time texts say the real duration (and the limit), no {TotalSeconds:0}");

// Q4: Windows Update's own setting (WUA NotificationLevel) is shown as information only - it never makes a node "safe"
foreach (var (level, error, want) in new (int?, string?, string)[]
{
    (0, null, "0 not configured"), (1, null, "1 disabled"), (2, null, "2 notify before download"), (3, null, "3 notify before install"),
    (4, null, "4 scheduled install"), (9, null, "9 unknown value"), (null, "COMException: denied", "not read (COMException: denied)"), (null, null, "not read"),
})
{
    var text = NodeLocal.WuaSettingText(level, error);
    Assert(text == $"Windows Update's own setting (NotificationLevel): {want} - information only, never read as safe",
        $"Q4: NotificationLevel {level?.ToString(CultureInfo.InvariantCulture) ?? "-"}: {text}");
}
foreach (var level in new int?[] { 1, 3, null })
{
    // no policy: not known, whatever WUA's own setting says (1 = disabled is not taken as "installs nothing")
    var wuaBuilt = NodeLocal.Build(new NodeLocalInput { Registry = new NodeRegistry(), WuaNotificationLevel = level });
    Assert(wuaBuilt.AutoInstall == null && wuaBuilt.WuaNotificationLevel == level && wuaBuilt.WuaSetting!.Contains("information only"),
        $"Q4: no policy and NotificationLevel {level?.ToString(CultureInfo.InvariantCulture) ?? "-"}: still not known ({wuaBuilt.AutoUpdate})");
}
var policyOff = NodeLocal.Build(new NodeLocalInput { Registry = new NodeRegistry { AuOptions = 4 }, WuaNotificationLevel = 1 });
Assert(policyOff.AutoInstall == true, "Q4: AUOptions 4 installs by itself even when WUA's own setting says disabled (the policy decides)");
var wuaLocal = Local();
wuaLocal.AutoUpdate = "AUOptions 7: downloads by itself";   // set by hand, as an older agent sends it: without its code
wuaLocal.T = null;
wuaLocal.WuaSetting = NodeLocal.WuaSettingText(3, null);
var wuaCheck = ClusterRunPlanner.Precheck(S2d(s => s with { Local = wuaLocal }), Req("S2N1"), "S2N1").Checks.Single(c => c.Id == "wu_auto_install");
Assert(wuaCheck.Value == "AUOptions 7: downloads by itself; Windows Update's own setting (NotificationLevel): 3 notify before install - information only, never read as safe"
    && wuaCheck.Ok == null, "Q4: the wu_auto_install check shows the policy and WUA's own setting, as information: " + wuaCheck.Value);

// C6-4: no Hyper-V on the node - no Msvm query, no VM wording in the report or the log (one decision: local.HyperV)
var queried = new List<string>();
WmiRows FakeQuery(string scope, string wql, string[] properties) { queried.Add($"{scope}: {wql}"); return WmiRows.Of(); }
var noHvInput = NodeLocal.WithHyperV(new NodeLocalInput(), false, FakeQuery);
Assert(queried.Count == 0 && noHvInput.HyperV == false && noHvInput.Vms == null && noHvInput.MemorySettings == null && noHvInput.VmSettings == null && noHvInput.Balancer == null,
    "C6-4: no Hyper-V - no query at all (no Msvm_*, no Hyper-V counters): " + string.Join(" | ", queried));
var hvInput = NodeLocal.WithHyperV(new NodeLocalInput(), true, FakeQuery);
Assert(hvInput.HyperV == true && queried.Count(q => q.Contains("Msvm_")) == 3 && queried.Count == 4 && queried.All(q => q.Contains("SELECT")),
    "C6-4: Hyper-V installed - the VMs, their memory, stop action and the memory counters are read");
queried.Clear();
var hvNotKnown = NodeLocal.WithHyperV(new NodeLocalInput(), null, FakeQuery);
Assert(hvNotKnown.HyperV == null && queried.Count == 4, "C6-4: Hyper-V not known - the VMs are read (a failed read is reported) and the report says not known");
Assert(NodeLocal.HyperVInstalled(() => false) == false && NodeLocal.HyperVInstalled(() => true) == true
       && NodeLocal.HyperVInstalled(() => throw new UnauthorizedAccessException("denied")) == null
       && NodeLocal.HyperVInstalled(() => throw new System.Security.SecurityException("denied")) == null,
    "C6-4: the vmms key - absent: no Hyper-V; present: installed; not readable: not known (never a guess)");
Assert(NodeLocal.Build(noHvInput with { Os = WmiRows.Of(R(("TotalVisibleMemorySize", 1024UL), ("FreePhysicalMemory", 512UL))) }) is { HyperV: false, Vms.Count: 0 },
    "C6-4: no Hyper-V - the report says so and has no VM");
var probeSource = File.ReadAllText(Path.Combine(FindRepo(), "src/OctofleetAgent.Service/Cluster/ClusterInventoryProbe.cs"));
Assert(!probeSource.Contains("Msvm_") && probeSource.Contains("NodeLocal.WithHyperV(input, hyperV,"),
    "C6-4: the probe's Hyper-V queries come only from NodeLocal.WithHyperV (no Msvm query of its own)");
// the file server cluster without Hyper-V: every text of both nodes' reports, as JSON and as logged, without a VM
Regex vmWord = new(@"\bVMs?\b|virtual machine", RegexOptions.IgnoreCase);
NodeLocalReport FsLocal() => With(Local(), l => { l.HyperV = false; l.Vms = new(); l.FreeMb = 12595; l.TotalMb = 16384; });
foreach (var (owner, node, last, updates) in new[] { ("FSN1", "FSN1", true, (List<string>?)null), ("FSN1", "FSN2", false, new List<string>()),
                                                      ("FSN2", "FSN2", false, new List<string> { "KB5070001" }) })
{
    var fsNoHv = Fs(owner) with { Local = FsLocal() };
    var fsLog = new List<string>();
    var fsReport = ClusterPretendExecutor.Run(JsonSerializer.Serialize(new { runId = "run-fs", mode = "pretend", node, clusterId = FsId, position = 1, count = 2, last, updates }),
        new FakeReader(new ClusterReadResult(fsNoHv, node, null, 300, 20)), (l, t) => fsLog.Add($"{l} {t}"), "0.12.2.0");
    var fsJson = JsonSerializer.Serialize(fsReport, new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase });
    // the texts only (a property name such as "vms" is no wording anyone reads)
    var fsTexts = Regex.Replace(fsJson, "\"[A-Za-z]+\":", "");
    var hits = vmWord.Matches(fsTexts + "\n" + string.Join("\n", fsLog)).Select(m => m.Value).Distinct().ToList();
    Assert(fsReport.Error == null && hits.Count == 0 && !fsJson.Contains("Msvm_"),
        $"C6-4: file server cluster without Hyper-V ({node}, updates {(updates == null ? "not sent" : updates.Count.ToString(CultureInfo.InvariantCulture))}): no VM wording and no Msvm in the report or the log: " + string.Join(", ", hits));
    Assert(Check(fsReport, RunSteps.Precheck, "node_memory") is { Label: "Hyper-V on this node (memory for moves)", Value: "no Hyper-V: memory not needed for moves", Ok: true }
           && !Step(fsReport, RunSteps.Drain).Checks.Any(c => c.Id == "non_clustered_vms"),
        $"C6-4: {node}: the memory check names Hyper-V, no check about VMs that are no cluster role");
    Assert(fsLog.Any(l => l.Contains("MB free; no Hyper-V; PowerShell:")), $"C6-4: {node}: the node values line says no Hyper-V (no VM count)");
}
// with Hyper-V (and not known) the VM texts stay
var s2dWithHv = ClusterRunPlanner.Evaluate(S2d(), Req("S2N2"), "S2N2");
Assert(Check(s2dWithHv, RunSteps.Precheck, "node_memory").Label == "This node's VMs and memory were read (for the capacity check)"
       && Step(s2dWithHv, RunSteps.Drain).Checks.Any(c => c.Id == "non_clustered_vms"), "C6-4: a Hyper-V node keeps its VM checks");
var hvUnknownChecks = ClusterRunPlanner.Evaluate(S2d(s => s with { Local = With(Local(), l => { l.HyperV = null; }) }), Req("S2N2"), "S2N2");
Assert(Step(hvUnknownChecks, RunSteps.Drain).Checks.Any(c => c.Id == "non_clustered_vms"), "C6-4: Hyper-V not known: the VM check stays (never a guess)");


// C7-1: every coded text of every report above renders back to exactly its English (the UI's rule: a translation is
// shown only when its English template gives the stored text) - with the templates the planner itself used
var coded = new List<object?> { healthy, n1, job, partial, full, other, lost, down, paused, vd, warnDisk, unread, cau, cauRes, wrong, otherCluster, s2dUnknown, fs1, fsCore, fs2, g1, single, withUpdates, noUpdates, withCsv, locked, noLocal, vmUnknown, back, failedRole, notOwner, ownersUnknown, fsAfter, offlineNow, wmiPlan, withLocal, byResource, none, noneDown, noHv, noHvNoMem, hvUnknown, restartOnly, pendingUnknown, withKbs, fsBack, lastBack, dag, noAap, exUnknown, wuaCheck, s2dWithHv, hvUnknownChecks, bigReport };
var codeErrors = new List<string>();
void RendersBack(string where, string en, JsonNode? node)
{
    if (node == null)
        return;
    string got;
    try { got = RenderRunText(node, runTemplates); }
    catch (Exception ex) { codeErrors.Add($"{where}: {ex.Message}"); return; }
    if (got != en)
        codeErrors.Add($"{where}: \"{got}\" != \"{en}\"");
}
var codedTexts = 0;
var plainLines = new List<string>();
// C7-1: a text left without a code is a name, an ID, a number or a value read from Windows - never words of ours (it
// would stay English in every language): no lower-case English word in it (the same list as E2E spec 154)
var englishWord = new Regex(@"\b(would|the|and|not|every|before|after|with|from|until|which|this|that|its|their|none|been|has|have|were|nothing|only|other|others|should|could|when|where|while|without|because|than|then|these|those|into|about|already|still|of|to|is|are|be|by|for|or|at|it|as|if|on|no|yes|read|moves?|checks?|nodes?|roles?|runs?|stops?|waits?)\b");
var plainEnglish = new List<string>();
void PlainWords(string where, Tx tx)
{
    if (tx.Node != null || string.IsNullOrEmpty(tx.En))
        return;
    var words = Regex.Replace(tx.En, @"\b(MSCluster|MSFT|Msvm|Win32)_[A-Za-z_.]+|HKLM\\\S+|\bS2D on \w+", "");   // Windows' own pool name ("S2D on <cluster>") is a value
    if (englishWord.IsMatch(words))
        plainEnglish.Add($"{where}: {tx.En}");
}
void CheckTexts(string where, RunCheck c)
{
    foreach (var field in new[] { "label", "reads", "value", "expected" })
    {
        var tx = c.Text(field);
        codedTexts += tx.Node != null ? 1 : 0;
        PlainWords($"{where} {c.Id}.{field}", tx);
        RendersBack($"{where} {c.Id}.{field}", tx.En, tx.Node);
    }
}
void StepTexts(string where, RunStepReport st)
{
    foreach (var (field, tx) in new[] { ("action", st.ActionText), ("reason", st.ReasonText) }.Concat(
                 (st.DetailTexts() ?? new()).Select((d, n) => ($"details[{n}]", d))))
    {
        codedTexts += tx.Node != null ? 1 : 0;
        PlainWords($"{where} {st.Step} {field}", tx);
        RendersBack($"{where} {st.Step} {field}", tx.En, tx.Node);
        // every step's action and reason is coded (a plain English line would stay English in every language)
        if (tx.Node == null && field is "action" or "reason")
            plainLines.Add($"{where} {st.Step} {field}: {tx.En}");
    }
    foreach (var c in st.Checks)
        CheckTexts($"{where} {st.Step}", c);
}
void WalkTexts(object? o)
{
    switch (o)
    {
        case NodeRunReport r:
            RendersBack($"{r.Node} stopReason", r.StopReason ?? "", r.T?["stopReason"]);
            foreach (var st in r.Steps)
                StepTexts(r.Node, st);
            break;
        case RunStepReport st: StepTexts("step", st); break;
        case RunCheck c: CheckTexts("check", c); break;
        case System.Collections.IEnumerable e and not string:
            foreach (var x in e) WalkTexts(x);
            break;
    }
}
foreach (var o in coded)
    WalkTexts(o);
Assert(codeErrors.Count == 0 && codedTexts > 1000,
    $"C7-1: every coded text renders back to its English ({codedTexts} texts, {runTemplates.Count} codes){string.Join("; ", codeErrors.Take(5))}");
Assert(templateConflicts.Count == 0, $"C7-1: a code has one template ({string.Join(", ", templateConflicts.Distinct())})");
Assert(plainEnglish.Count == 0, $"C7-1: a text without a code has no English words ({plainEnglish.Distinct().Count()}): {string.Join("; ", plainEnglish.Distinct().Take(8))}");
Assert(plainLines.Count == 0, $"C7-1: every step line is coded {string.Join("; ", plainLines.Distinct().Take(5))}");
var unreadable = ClusterPretendExecutor.Run(payload, new FakeReader(null), (_, _) => { }, "test");
RendersBack("error", unreadable.Error ?? "", unreadable.T?["error"]);
Assert(unreadable.T?["error"] != null && codeErrors.Count == 0, $"C7-1: the read error is coded ({unreadable.Error})");
Assert(ClusterRunPlanner.AndList(new[] { "A" }).En == "A" && ClusterRunPlanner.AndList(new[] { "A", "B" }).En == "A and B"
       && ClusterRunPlanner.AndList(new[] { "A", "B", "C" }) is { En: "A, B and C", Node: not null }, "C7-1: names in a list: the \"and\" is coded");
Assert(Local().AutoUpdate == Local().AutoUpdateText().En && Local().T?["autoUpdate"] != null, "C7-1: the test's node values carry their codes like the agent's");
// C7-1: the E2E spec's agent reports (a German run page has no English sentence) come from this planner, never by hand:
// an S2D cluster with VMs (one that is no cluster role) and a file server cluster without Hyper-V. The committed file
// must be what the planner makes now (CRUN_WRITE_E2E=1 writes it); only the measured times are fixed.
var e2ePath = Path.Combine(FindRepo(), "tests/e2e/specs/fixtures/cluster-run-texts.json");
var e2eOptions = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase, DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull, WriteIndented = true,
    Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping };
JsonObject E2eReport(ClusterSnapshot snapshot, string node, int position, int count, bool last, List<string> updates)
{
    var r = ClusterPretendExecutor.Run(JsonSerializer.Serialize(new { runId = "RUN", mode = "pretend", node, clusterId = snapshot.Id, position, count, last, updates }),
        new FakeReader(new ClusterReadResult(snapshot, node, null, 300, 20)), (_, _) => { }, "0.12.2.0");
    var o = JsonSerializer.SerializeToNode(r, e2eOptions)!.AsObject();
    foreach (var (key, value) in new (string, JsonNode)[] { ("readAt", "2026-12-17T09:05:00.000Z"), ("readMs", 300), ("planMs", 1), ("cpuMs", 20) })
        if (o.ContainsKey(key)) o[key] = value.DeepClone();
    o.Remove("queryCpuMs");
    if (o["log"] is JsonArray log)   // the log lines' own time stamps
        o["log"] = new JsonArray(log.Select(l => (JsonNode?)JsonValue.Create(Regex.Replace(Regex.Replace(l!.GetValue<string>(), @"^\d{4}-\d\d-\d\dT[\d:.]+Z ", "2026-12-17T09:05:00.000Z "),
            @"\bplanned in \d+ ms\b", "planned in 1 ms")))   // the planner's measured time: 0 ms in one run, 1 ms in the next
            .ToArray());
    return o;
}
VmItem FixedVm(string name, long mb, int n) => Vm(name, mb) with { Id = $"00000000-0000-4000-8000-00000000000{n}" };
NodeLocalReport HvLocal(params VmItem[] vms) => With(Local(vms), l => { l.ReadAt = "2026-12-17T09:00:00.000Z"; });
var e2eS2d = new JsonObject();
var s2dLocals = new Dictionary<string, NodeLocalReport> { ["S2N1"] = HvLocal(FixedVm("VM2", 8192, 2)), ["S2N2"] = HvLocal(FixedVm("VM1", 8192, 1), FixedVm("LOCAL01", 2048, 4)),
    ["S2N3"] = HvLocal(FixedVm("VM3", 4096, 3)) };
foreach (var (n, i) in new[] { ("S2N2", 1), ("S2N3", 2), ("S2N1", 3) })
    e2eS2d[n] = E2eReport(S2d(s => s with { Local = s2dLocals[n] }), n, i, 3, i == 3, new() { "KB5070001" });
var e2eFs = new JsonObject();
foreach (var (n, i) in new[] { ("FSN2", 1), ("FSN1", 2) })
    e2eFs[n] = E2eReport(Fs("FSN1") with { Local = FsLocal() }, n, i, 2, i == 2, new() { "KB5070001" });
var e2eJson = new JsonObject { ["s2d"] = e2eS2d, ["fs"] = e2eFs }.ToJsonString(e2eOptions).Replace("\r\n", "\n") + "\n";
if (Environment.GetEnvironmentVariable("CRUN_WRITE_E2E") == "1")
{
    Directory.CreateDirectory(Path.GetDirectoryName(e2ePath)!);
    File.WriteAllText(e2ePath, e2eJson);
}
Assert(File.Exists(e2ePath) && File.ReadAllText(e2ePath) == e2eJson,
    "C7-1: tests/e2e/specs/fixtures/cluster-run-texts.json is what the planner makes now (rerun with CRUN_WRITE_E2E=1)");
foreach (var e2eReport in e2eS2d.Concat(e2eFs).Select(r => r.Value!.AsObject()))
    Assert(e2eReport["steps"]!.AsArray().Count > 0 && e2eReport["error"] == null, $"C7-1: the E2E report of {e2eReport["node"]} has its steps");

if (Environment.GetEnvironmentVariable("CRUN_TEMPLATES") is { Length: > 0 } templatesPath)
    File.WriteAllText(templatesPath, JsonSerializer.Serialize(runTemplates.OrderBy(t => t.Key, StringComparer.Ordinal)
        .ToDictionary(t => t.Key, t => t.Value.Other == null ? (object)t.Value.One : new { one = t.Value.One, other = t.Value.Other }),
        new JsonSerializerOptions { WriteIndented = true }));
Console.WriteLine(failures == 0 ? "All cluster run (pretend) tests passed." : $"{failures} cluster run test(s) FAILED.");
return failures == 0 ? 0 : 1;

/// <summary>The UI's renderer (frontend/src/lib/run-text.ts) in C#: a node with the English templates</summary>
static string RenderRunText(JsonNode node, Dictionary<string, (string One, string? Other)> templates)
{
    if (node is JsonValue v)
        return v.GetValue<string>();
    var o = node.AsObject();
    if (o["j"] is { } sep)
        return string.Join(sep.GetValue<string>(), o["i"]!.AsArray().Select(i => RenderRunText(i!, templates)));
    var code = o["c"]!.GetValue<string>();
    if (!templates.TryGetValue(code, out var t))
        throw new InvalidOperationException($"unknown code {code}");
    var args = o["a"]!.AsObject();
    var template = t.Other == null ? t.One : args["count"] is JsonValue c && c.GetValue<string>() == "1" ? t.One : t.Other;
    return Regex.Replace(template, @"\{([A-Za-z][A-Za-z0-9]*)\}", m => args[m.Groups[1].Value] is { } a
        ? RenderRunText(a, templates) : throw new InvalidOperationException($"{code}: no {m.Groups[1].Value}"));
}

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
