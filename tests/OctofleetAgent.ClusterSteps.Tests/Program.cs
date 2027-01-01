using System.Diagnostics;
using System.Text.Json;
using OctofleetAgent.ClusterSteps.Tests;
using OctofleetAgent.Service;
using OctofleetAgent.Service.Cluster;
using OctofleetAgent.Service.Cluster.Run;
using OctofleetAgent.Service.Cluster.Steps;

// The changing steps of a confirmed cluster run (cluster_step) against fake clusters (FakeCluster: invented names): the
// preconditions refuse before anything is done, each step runs its one command and waits for its end state with a time
// limit, a failure is never undone and returns the manual commands, the restart needs a permit the guard checks.
var failures = 0;
void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

// C7-1: every step result of these tests, and the templates of every code they use (Tx.Observer: tests only)
var seenResults = new List<StepResult>();
StepResult Seen(StepResult r) { lock (seenResults) seenResults.Add(r); return r; }
var stepTemplates = new Dictionary<string, (string One, string? Other)>(StringComparer.Ordinal);
var stepTemplateConflicts = new List<string>();
Tx.Observer = (code, one, other) =>
{
    lock (stepTemplates)
    {
        if (stepTemplates.TryGetValue(code, out var known) && known != (one, other))
            stepTemplateConflicts.Add(code);
        stepTemplates[code] = (one, other);
    }
};

var clock = new DateTimeOffset(2026, 12, 17, 9, 0, 0, TimeSpan.Zero);
var sleeps = new List<TimeSpan>();
var logs = new List<string>();
var restarts = new List<ClusterRestartPermit>();
string? restartAnswer = null;
ClusterStepExecutor Executor(FakeCluster c) => new(c, c, permit => { restarts.Add(permit); return restartAnswer; },
    (pause, _) => { sleeps.Add(pause); clock += pause; }, () => clock, (level, line) => logs.Add($"[{level}] {line}"));
string Payload(string node, string step, string clusterId = FakeCluster.S2dId, int timeout = 600, string mode = "confirm",
    List<DrainedRole>? roles = null, object? healthWait = null) =>
    JsonSerializer.Serialize(new { runId = "run-7", node, clusterId, step, attempt = 1, timeoutSeconds = timeout, pollSeconds = 15, mode,
        roles = roles?.Select(r => new { name = r.Name, type = r.Type, core = r.Core, state = r.State }), healthWait });
StepResult RunStep(FakeCluster c, string node, string step, int timeout = 600, string? clusterId = null, List<DrainedRole>? roles = null, object? healthWait = null)
{
    c.Local = node;
    return Seen(Executor(c).Run(Payload(node, step, clusterId ?? c.Id, timeout, roles: roles, healthWait: healthWait), "0.12.3.0", CancellationToken.None));
}

// === a 3-node S2D cluster, node 2 through every step ===
var s2d = FakeCluster.ThreeNodeS2d();
var drain = RunStep(s2d, "S2N2", RunSteps.Drain);
Assert(drain.Result == StepResults.Done && s2d.Commands.Single() == "Suspend-ClusterNode -Name 'S2N2' -Drain -Wait -ErrorAction Stop | Out-Null",
    "drain: one command, done");
Assert(s2d.Roles.Single(r => r.Name == "VM1").Owner == "S2N3" && drain.After!.RolesOnTarget == "none" && drain.Before!.RolesOnTarget == "VM1",
    "drain: VM1 moved to its next preferred owner; before VM1, after none");
Assert(drain.Checks.Single(c => c.Id == "others_up").Ok == true && drain.Checks.Single(c => c.Id == "target_disks").Value == "0 of 6 In Maintenance Mode",
    "drain: the preconditions with their values");
Assert(drain.DoneValue == "Paused, drain Completed, roles on it: none", "drain: the end state read");
Assert(drain.Drained!.Select(d => d.Name).SequenceEqual(new[] { "VM1" }) && drain.Drained![0] is { Type: 111, State: 0, Core: false },
    "drain: the result lists the roles it moved, with their state before");

var mOn = RunStep(s2d, "S2N2", RunSteps.MaintenanceOn);
Assert(mOn.Result == StepResults.Done && mOn.Command!.EndsWith("Where-Object FriendlyName -eq 'S2N2' | Enable-StorageMaintenanceMode -ErrorAction Stop"),
    "maintenance on: the scale unit's command, done");
Assert(sleeps.Count == 1 && sleeps[0] == TimeSpan.FromSeconds(15) && mOn.DoneValue == "6 of 6 In Maintenance Mode",
    "maintenance on: polled with a 15 s pause (no busy loop) until 6 of 6 disks were in maintenance");

var restart = RunStep(s2d, "S2N2", RunSteps.Restart);
Assert(restart.Result == StepResults.Done && restarts.Count == 1 && s2d.Commands.Count == 2, "restart: initiated once, through the permit, no command");
var permit = restarts[0];
Assert(permit is { Paused: true, RolesOwned: 0, S2d: true, Disks: 6, DisksInMaintenance: 6, RunId: "run-7", Node: "S2N2" },
    "restart: the permit holds what was read right before");
var member = new ClusterMembership(ClusterState.Member, "S2DCLU", new[] { "S2N1", "S2N2", "S2N3" }, true, null);
Assert(ClusterRestartGuard.Decide(member, RestartCaller.ClusterRun, permit, clock, "S2N2") == null, "guard: a cluster run's restart with a permit that holds");

var mOff = RunStep(s2d, "S2N2", RunSteps.MaintenanceOff);
Assert(mOff.Result == StepResults.Done && s2d.Node("S2N2").Maintenance == 0, "maintenance off: done");
var resume = RunStep(s2d, "S2N2", RunSteps.Resume);
Assert(resume.Result == StepResults.Done && s2d.Commands.Last() == "Resume-ClusterNode -Name 'S2N2' -Failback NoFailBack -ErrorAction Stop | Out-Null"
    && s2d.Roles.Single(r => r.Name == "VM1").Owner == "S2N3", "resume without failback: VM1 stays on S2N3");
s2d.StartRepair(3);
var sleepsBefore = sleeps.Count;
var wait = RunStep(s2d, "S2N2", RunSteps.WaitHealthy);
Assert(wait.Result == StepResults.Done && wait.Command == null && sleeps.Count - sleepsBefore >= 1, "wait: no command, polled until the repair finished");
Assert(wait.DoneValue!.StartsWith("every node Up, no storage job"), "wait: every node Up, no storage job, virtual disks healthy, no disk in maintenance");
var failback = RunStep(s2d, "S2N2", RunSteps.Failback, roles: drain.Drained);
Assert(failback.Result == StepResults.Done && s2d.Roles.Single(r => r.Name == "VM1").Owner == "S2N2"
    && s2d.Commands.Last() == "Move-ClusterVirtualMachineRole -Name 'VM1' -Node 'S2N2' -MigrationType Live -ErrorAction Stop | Out-Null",
    "failback: VM1 back on S2N2 by a live migration of exactly the drained role");
var reb = RunStep(s2d, "S2N2", RunSteps.Rebalance);
Assert(reb.Result == StepResults.Done && s2d.Commands.Last() == "Move-ClusterVirtualMachineRole -Name 'VM3' -Node 'S2N1' -MigrationType Live -ErrorAction Stop | Out-Null"
    && s2d.Roles.Single(r => r.Name == "VM3").Owner == "S2N1", "rebalance: VM3 live-migrated to its first preferred owner");
var again = RunStep(s2d, "S2N2", RunSteps.Rebalance);
Assert(again.Result == StepResults.Skipped && again.Command == null, "rebalance again: nothing to do, skipped");

// === refusals: nothing is done ===
var paused = FakeCluster.ThreeNodeS2d();
paused.Node("S2N3").State = 2;
var refused = RunStep(paused, "S2N2", RunSteps.Drain);
Assert(refused.Result == StepResults.Refused && paused.Commands.Count == 0 && refused.Reason.Contains("S2N3 Paused"),
    "another node paused: drain refused, nothing done (one node offline at a time)");
Assert(refused.ManualRollback.Contains("Resume-ClusterNode -Name 'S2N2' -Failback Immediate") && refused.ManualContinue.Any(l => l.StartsWith("Get-ClusterNode")),
    "a refusal returns the manual commands");
var repair = FakeCluster.ThreeNodeS2d();
repair.StorageJobs = 1;
var r1 = RunStep(repair, "S2N2", RunSteps.Drain);
Assert(r1.Result == StepResults.Refused && r1.Checks.Single(c => c.Id == "storage_jobs").Ok == false && repair.Commands.Count == 0,
    "a storage job running: drain refused");
var other = FakeCluster.ThreeNodeS2d();
other.Node("S2N1").Maintenance = 6;
Assert(RunStep(other, "S2N2", RunSteps.Drain) is { Result: "refused" } r2 && r2.Reason.Contains("S2N1: 6 of 6") && other.Commands.Count == 0,
    "another scale unit in maintenance: refused");
var partial = FakeCluster.ThreeNodeS2d();
partial.Node("S2N2").Maintenance = 2;
Assert(RunStep(partial, "S2N2", RunSteps.Drain).Result == StepResults.Refused && partial.Commands.Count == 0, "the node's disks partly in maintenance: refused, not touched");
var down = FakeCluster.ThreeNodeS2d();
down.Node("S2N1").State = 1;
Assert(RunStep(down, "S2N2", RunSteps.Drain).Result == StepResults.Refused && down.Commands.Count == 0, "a node Down: refused");
var cau = FakeCluster.ThreeNodeS2d();
cau.Roles.Add(new FakeCluster.R { Name = "CAUclu1", Owner = "S2N1", Type = 117 });
Assert(RunStep(cau, "S2N2", RunSteps.Drain) is { Result: "refused" } r3 && r3.Reason.Contains("CAU"), "CAU configured: refused");
var wrongNode = FakeCluster.ThreeNodeS2d();
wrongNode.Local = "S2N1";
Assert(Seen(Executor(wrongNode).Run(Payload("S2N2", RunSteps.Drain), null, CancellationToken.None)).Result == StepResults.Refused && wrongNode.Commands.Count == 0,
    "a job for another node: refused");
var wrongCluster = FakeCluster.ThreeNodeS2d();
Assert(RunStep(wrongCluster, "S2N2", RunSteps.Drain, clusterId: FakeCluster.FsId).Result == StepResults.Refused && wrongCluster.Commands.Count == 0,
    "a job for another cluster: refused");
var unread = FakeCluster.ThreeNodeS2d();
unread.ReadFails = true;
Assert(RunStep(unread, "S2N2", RunSteps.Drain) is { Result: "refused" } r4 && r4.Reason.Contains("could not be read") && unread.Commands.Count == 0,
    "the cluster not readable: refused (unknown is never healthy)");
var notPaused = FakeCluster.ThreeNodeS2d();
Assert(RunStep(notPaused, "S2N2", RunSteps.MaintenanceOn).Result == StepResults.Refused && notPaused.Commands.Count == 0,
    "maintenance on before the drain: refused");
var restartsBefore = restarts.Count;
Assert(RunStep(notPaused, "S2N2", RunSteps.Restart).Result == StepResults.Refused && restarts.Count == restartsBefore,
    "restart of a node that is not paused: refused, no restart asked");
var noMaintenance = FakeCluster.ThreeNodeS2d();
noMaintenance.Node("S2N2").State = 2;
noMaintenance.Node("S2N2").Drain = 2;
noMaintenance.Roles.Single(r => r.Name == "VM1").Owner = "S2N3";
Assert(RunStep(noMaintenance, "S2N2", RunSteps.Restart) is { Result: "refused" } r5 && r5.Reason.Contains("0 of 6") && restarts.Count == restartsBefore,
    "restart of an S2D node whose disks are not in maintenance: refused");

// === failures: the node is left as it is, never undone ===
var stuck = FakeCluster.ThreeNodeS2d();
stuck.Roles.Single(r => r.Name == "VM1").Stuck = true;
var stuckDrain = RunStep(stuck, "S2N2", RunSteps.Drain, timeout: 60);
Assert(stuckDrain.Result == StepResults.Failed && stuckDrain.Reason.Contains("within 60 s") && stuckDrain.Reason.Contains("VM1"),
    "a role that does not leave: the drain fails after its time, naming VM1");
Assert(stuck.Commands.Count == 1 && stuck.Node("S2N2").State == 2, "no undo: one command, the node stays paused");
Assert(stuckDrain.ManualRollback.Contains("Resume-ClusterNode -Name 'S2N2' -Failback Immediate"), "the rollback by hand: resume with failback");
var maintenanceStuck = FakeCluster.ThreeNodeS2d();
maintenanceStuck.MaintenanceStuck = true;
RunStep(maintenanceStuck, "S2N2", RunSteps.Drain);
var mStuck = RunStep(maintenanceStuck, "S2N2", RunSteps.MaintenanceOn, timeout: 120);
Assert(mStuck.Result == StepResults.Failed && mStuck.DoneValue == "5 of 6 In Maintenance Mode" && maintenanceStuck.Commands.Count == 2,
    "5 of 6 disks in maintenance after 120 s: failed, nothing undone");
Assert(mStuck.ManualRollback.Any(l => l.EndsWith("Disable-StorageMaintenanceMode")) && mStuck.ManualContinue.Any(l => l.EndsWith("Enable-StorageMaintenanceMode")),
    "manual commands: enable again to continue, disable to roll back");
var exitFails = FakeCluster.ThreeNodeS2d();
exitFails.ExitCode = 1;
var failedCommand = RunStep(exitFails, "S2N2", RunSteps.Drain);
Assert(failedCommand.Result == StepResults.Failed && failedCommand.ExitCode == 1 && failedCommand.Reason.Contains("not in a state")
    && exitFails.Commands.Count == 1, "a command that fails: failed with its error, nothing else run");
restartAnswer = "Restart refused: the cluster run's permit does not hold (x)";
var drained = FakeCluster.ThreeNodeS2d();
RunStep(drained, "S2N2", RunSteps.Drain);
RunStep(drained, "S2N2", RunSteps.MaintenanceOn);
Assert(RunStep(drained, "S2N2", RunSteps.Restart) is { Result: "failed" } r6 && r6.Reason.Contains("permit does not hold"), "a refused restart: the step fails with the refusal");
restartAnswer = null;

// === a 2-node file server cluster with affinity, no S2D ===
var fs = FakeCluster.FileServer();
var fsDrain = RunStep(fs, "FSN1", RunSteps.Drain);
Assert(fsDrain.Result == StepResults.Done && fs.Roles.Single(r => r.Name == "FS-DATA").Owner == "FSN2", "file server: the role moves to FSN2");
var fastWait = new { minWaitSeconds = 0, healthyReads = 1, readIntervalSeconds = 30, stuckMinutes = 20 };
Assert(RunStep(fs, "FSN1", RunSteps.MaintenanceOn) is { Result: "skipped" } sk && sk.Reason == "the cluster has no S2D", "no S2D: storage maintenance skipped");
Assert(RunStep(fs, "FSN1", RunSteps.Restart).Result == StepResults.Done && restarts.Last() is { S2d: false, Disks: 0 }, "no S2D: restart with a permit without disks");
Assert(RunStep(fs, "FSN1", RunSteps.MaintenanceOff).Result == StepResults.Skipped, "no S2D: maintenance off skipped");
Assert(RunStep(fs, "FSN1", RunSteps.Resume).Result == StepResults.Done && fs.Roles.Single(r => r.Name == "FS-DATA").Owner == "FSN2", "resume: FS-DATA stays on FSN2");
Assert(RunStep(fs, "FSN1", RunSteps.WaitHealthy, healthWait: fastWait) is { Result: "done" } w && w.DoneValue!.StartsWith("every node Up - "),
    "wait without S2D: every node Up (no repair)");
Assert(RunStep(fs, "FSN1", RunSteps.Failback, roles: fsDrain.Drained).Result == StepResults.Done && fs.Roles.Single(r => r.Name == "FS-DATA").Owner == "FSN1",
    "failback: the file server role back on the node it prefers (backups run there)");
var fs2 = FakeCluster.FileServer();
fs2.Roles.Single(r => r.Name == "FS-DATA").Owner = "FSN2";
var fsReb = RunStep(fs2, "FSN2", RunSteps.Rebalance);
Assert(fsReb.Result == StepResults.Done && fs2.Commands.Single() == "Move-ClusterGroup -Name 'FS-DATA' -Node 'FSN1' -ErrorAction Stop | Out-Null",
    "rebalance: Move-ClusterGroup for a role that is not a VM");

// === C5: wait until healthy - a minimum wait, N healthy reads in a row, each read logged (state sequences) ===
var wait3 = new { minWaitSeconds = 60, healthyReads = 3, readIntervalSeconds = 30, stuckMinutes = 20 };
StepResult Wait(FakeCluster c, object settings, int timeout = 3600)
{
    // the node is back and resumed: wait_healthy is the step after resume
    return RunStep(c, "S2N2", RunSteps.WaitHealthy, timeout: timeout, healthWait: settings);
}
var calm = FakeCluster.ThreeNodeS2d();
var t0 = clock;
var firstRead = Wait(calm, wait3);
Assert(firstRead.Result == StepResults.Done && firstRead.Reads!.Count == 5 && clock - t0 == TimeSpan.FromSeconds(120),
    $"healthy at the first read: not before 60 s, then 3 reads in a row 30 s apart (reads at 0, 30, 60, 90, 120 s; {firstRead.Reads!.Count} reads)");
Assert(firstRead.Reads![0].Contains("not counted: the minimum wait of 60 s") && firstRead.Reads[2].Contains("healthy read 1 of 3")
    && firstRead.Reads[4].Contains("3 reads in a row") && logs.Count(l => l.Contains("wait_healthy") && l.Contains(": read - ")) >= 5,
    "each read is logged with its value");
var dip = FakeCluster.ThreeNodeS2d();
var noMin = new { minWaitSeconds = 0, healthyReads = 3, readIntervalSeconds = 30, stuckMinutes = 20 };
// healthy, then a repair starts (a virtual disk degraded, a job whose percent rises), then healthy again (read 1 is the
// step's own read for its preconditions; the wait's reads start with read 2)
dip.OnRead = (n, c) =>
{
    if (n == 4) { c.StartRepair(4); c.JobPercent = r => 20 + 20 * (r - 4); }
};
var dipResult = Wait(dip, noMin);
var dipReads = dipResult.Reads!;
Assert(dipResult.Result == StepResults.Done && dipReads[0].Contains("healthy read 1 of 3") && dipReads[1].Contains("healthy read 2 of 3")
    && dipReads[2].Contains("1 storage job running") && dipReads[2].Contains("virtual disks Volume1 Warning") && dipReads[2].Contains("repair: Repair0 Running 20%")
    && dipReads[3].Contains("Running 40%"),
    "healthy -> degraded + repair job: the healthy reads start again, the repair's progress is shown");
var afterRepair = dipReads.FindLastIndex(l => l.Contains("healthy read 1 of 3"));
Assert(afterRepair > 3 && dipReads.Count == afterRepair + 3 && dipReads.Last().Contains("3 reads in a row"),
    $"-> healthy again: done only after 3 healthy reads in a row after the repair ({dipReads.Count} reads)");
var flaky = FakeCluster.ThreeNodeS2d();
flaky.OnRead = (n, c) => c.ReadFails = n == 3;
var flakyResult = Wait(flaky, noMin);
Assert(flakyResult.Result == StepResults.Done && flakyResult.Reads![0].Contains("healthy read 1 of 3") && flakyResult.Reads[1].Contains("read failed (WMI timed out)")
    && flakyResult.Reads[2].Contains("healthy read 1 of 3") && flakyResult.Reads.Count == 5,
    "a read that fails counts as not healthy (the 3 in a row start again), it is no failure on its own");
var never = FakeCluster.ThreeNodeS2d();
never.VirtualDiskCodes = new() { 3 };   // Degraded, no repair job
var neverResult = Wait(never, wait3, timeout: 600);
Assert(neverResult.Result == StepResults.Failed && neverResult.Reason.StartsWith("the cluster was not healthy within 10 min: virtual disks Volume1"),
    "never healthy: fails at the time limit with what was not healthy");

// === C6: a repair that runs is waited for; failed or stuck stops at once, the node left as it is ===
var running = FakeCluster.ThreeNodeS2d();
running.StartRepair(30);
running.JobPercent = r => Math.Min(99, 3 * r);
var runningResult = Wait(running, wait3);
Assert(runningResult.Result == StepResults.Done && runningResult.Reads!.Count(l => l.Contains("repair: Repair0 Running")) >= 25,
    "a long repair whose percent rises: waited for (no stuck), with its progress");
var still = FakeCluster.ThreeNodeS2d();
still.StartRepair(1000);
var stillResult = Wait(still, wait3);
Assert(stillResult.Result == StepResults.Failed && stillResult.Reason.StartsWith("the storage repair is stuck: job Repair0 at 40% has not moved for 20 min")
    && stillResult.Reads!.Count == 41, $"a repair at the same percent for 20 min: stuck, stops ({stillResult.Reads!.Count} reads)");
foreach (var (state, name) in new[] { (8, "Terminated"), (9, "Killed"), (10, "Exception") })
{
    var bad = FakeCluster.ThreeNodeS2d();
    bad.StartRepair(10);
    bad.OnRead = (n, c) => { if (n == 3) c.JobState = state; };
    var badResult = Wait(bad, wait3);
    Assert(badResult.Result == StepResults.Failed && badResult.Reason.StartsWith($"the storage repair failed: job Repair0 is {name} (JobState {state})")
        && badResult.Reads!.Count == 2 && bad.Commands.Count == 0, $"a repair job {name}: stops at the read that sees it, nothing done");
}
var unhealthyDisk = FakeCluster.ThreeNodeS2d();
unhealthyDisk.StartRepair(10);
unhealthyDisk.OnRead = (n, c) => { if (n == 2) c.FailedDiskNode = "S2N2"; };
Assert(Wait(unhealthyDisk, wait3) is { Result: "failed" } ud && ud.Reason.StartsWith("a disk failed: S2N2-Disk3 of S2N2 is Unhealthy (serial SN-0003)"),
    "a physical disk Unhealthy during the repair: stops at once");
var lostDisk = FakeCluster.ThreeNodeS2d();
lostDisk.FailedDiskNode = "S2N1";
lostDisk.FailedDiskHealth = 0;
lostDisk.FailedDiskCode = 13;
Assert(Wait(lostDisk, wait3) is { Result: "failed" } ld && ld.Reason.Contains("S2N1-Disk3 of S2N1 is Lost Communication"),
    "a physical disk with Lost Communication (code 13): stops at once");
foreach (var (code, name) in new[] { (0xD003, "Incomplete"), (0xD002, "Detached") })
{
    var vdBad = FakeCluster.ThreeNodeS2d();
    vdBad.StartRepair(10);
    vdBad.VirtualDiskCodes = new() { 3, code };
    Assert(Wait(vdBad, wait3) is { Result: "failed" } vb && vb.Reason == $"a virtual disk failed: Volume1 is {name}; the run stops here, the node is left as it is",
        $"a virtual disk {name}: stops at once");
}
// === the wait and the checks before the failback are one rule (lab 2026-12-26: a wait ended after 3 healthy reads over a
// Health Service fault that was there since before the resume; 6 s later the check before the failback stopped the run) ===
HealthFaultItem ServerDown(string node, int? severity = 6) => new("Microsoft.Health.FaultType.Server.Down", "{f-1}", severity,
    MsftStorageDiagnoseResult.PerceivedSeverity.Name(severity), MsftStorageDiagnoseResult.PerceivedSeverity.Blocks(severity),
    $"Other servers in the cluster cannot reach server '{node}'.", $"Server '{node}'", null, new());
HealthFaultItem PoolSpace() => new("Microsoft.Health.FaultType.StoragePool.PoolCapacityThresholdExceeded", "{f-2}", 4, "Minor / Informational", false,
    "The storage pool is running out of capacity.", "Storage Pool 'pool'", null, new());
(FakeCluster Cluster, StepResult Result, TimeSpan Took) Replay(Action<int, FakeCluster>? change, int timeout = 3600, Action<FakeCluster>? setUp = null)
{
    // the real times: disks in maintenance and the repair Suspended in the reads at 0 and 30 s, gone at 60 s; both faults
    // there from the start (read 1 is the step's own, for its preconditions)
    var c = FakeCluster.ThreeNodeS2d();
    c.Local = "S2N3";
    c.Node("S2N3").Maintenance = 4;
    c.StorageJobs = 2;
    c.JobState = 5;
    c.Faults = new() { ServerDown("S2N3"), PoolSpace() };
    setUp?.Invoke(c);
    c.OnRead = (n, x) =>
    {
        if (n == 4) { x.Node("S2N3").Maintenance = 0; x.StorageJobs = 0; x.JobState = 4; }
        change?.Invoke(n, x);
    };
    var began = clock;
    var executor = new ClusterStepExecutor(c, c, _ => null, (pause, _) => clock += pause, () => clock, (level, line) => logs.Add($"[{level}] {line}"));
    var r = Seen(executor.Run(Payload("S2N3", RunSteps.WaitHealthy, timeout: timeout, healthWait: wait3), "0.12.3.0", CancellationToken.None));
    return (c, r, clock - began);
}
bool FailbackGoes(FakeCluster c) => ClusterStepRules.Preconditions(RunSteps.Failback, c.Read().Snapshot!, "S2N3", c.Id, "S2N3", new List<DrainedRole>()).All(k => k.Ok != false);
var faultGone = Replay((n, c) => { if (n == 12) c.Faults = new() { PoolSpace() }; });
Assert(faultGone.Result.Result == StepResults.Done && faultGone.Result.Reads!.Count == 13 && faultGone.Took == TimeSpan.FromSeconds(360),
    $"replay: the fault gone after 5 min: healthy 60 s later, after 3 reads without it ({faultGone.Result.Reads!.Count} reads, {faultGone.Took.TotalSeconds} s)");
Assert(faultGone.Result.Reads![2].Contains("Health Service faults: Critical / Error: Microsoft.Health.FaultType.Server.Down (Server 'S2N3')")
    && faultGone.Result.Reads.Take(10).All(l => !l.Contains("healthy read")) && FailbackGoes(faultGone.Cluster),
    "replay: each read before names the fault and none counts; then the check before the failback passes");
var faultStays = Replay(null, timeout: 600);
Assert(faultStays.Result.Result == StepResults.Failed && faultStays.Took == TimeSpan.FromSeconds(600) && faultStays.Cluster.Commands.Count == 0
    && faultStays.Result.Reason.StartsWith("the cluster was not healthy within 10 min: Health Service faults: Critical / Error: Microsoft.Health.FaultType.Server.Down (Server 'S2N3')"),
    $"replay: the fault stays: the wait stops at its limit with the fault in the reason, nothing done ({faultStays.Result.Reason})");
var unreadThenFine = Replay((n, c) => { c.Faults = new(); c.FaultsNotRead = n < 8; });
Assert(unreadThenFine.Result.Result == StepResults.Done && unreadThenFine.Result.Reads![3].Contains("Health Service faults: not read: Diagnose did not answer")
    && unreadThenFine.Result.Reads.Count == 9, $"faults not read: waits, says so, done 3 reads after they can be read ({unreadThenFine.Result.Reads!.Count} reads)");
var neverRead = Replay((_, c) => c.FaultsNotRead = true, timeout: 600);
Assert(neverRead.Result.Result == StepResults.Failed && neverRead.Result.Reason.Contains("Health Service faults: not read: Diagnose did not answer"),
    $"faults never read: stops at the limit with that reason ({neverRead.Result.Reason})");
var faultAgain = Replay((n, c) => c.Faults = n is 6 ? new() { ServerDown("S2N3") } : new());
Assert(faultAgain.Result.Result == StepResults.Done && faultAgain.Result.Reads![3].Contains("healthy read 2 of 3") && faultAgain.Result.Reads[4].Contains("Server.Down")
    && faultAgain.Result.Reads.Count == 8, $"a fault that comes back after 2 healthy reads: the 3 in a row start again ({string.Join(" | ", faultAgain.Result.Reads!)})");
Assert(Replay((n, c) => c.Faults = new() { PoolSpace() }) is { Result.Result: "done" } minor && minor.Result.Reads!.Count == 5,
    "a fault that does not block (severity 4) does not hold the wait: as fast as before");
Assert(Replay((n, c) => c.Faults = new() { ServerDown("S2N3", null) }, timeout: 300).Result.Result == StepResults.Failed, "a fault without a severity: unknown, waits");
// the other parts the check before the failback asks for and the wait did not look at
foreach (var (what, set, text) in new (string, Action<FakeCluster>, string)[]
{
    ("the Health resource Online Pending", c => c.Roles[1] = FakeCluster.SddcGroup("S2N1", 129), "Health Service: Health (Health Service) "),
    ("the disks of the node not seen again", c => c.Node("S2N3").Disks = 0, "The disks of scale unit S2N3 are known"),
    ("S2D not known", c => c.S2d = null, "Whether S2D is enabled is known: unknown"),
    ("the node gone from the cluster", c => c.Nodes.RemoveAll(n => n.Name == "S2N3"), "The node is a node of this cluster"),
})
{
    var held = Replay((n, c) => { c.Faults = new(); if (n >= 5) set(c); }, timeout: 300);
    Assert(held.Result.Result == StepResults.Failed && held.Result.Reason.Contains(text) && !FailbackGoes(held.Cluster),
        $"{what}: the wait does not end, as the failback would be refused ({held.Result.Reason})");
}
// the same rule for every node of a run, an automatic run and the check after the installations (all nodes Up)
Assert(Replay(null, timeout: 300, setUp: c => { c.Node("S2N3").Maintenance = 0; c.StorageJobs = 0; }).Result.Reason.Contains("Server.Down"),
    "the health check after a staged run's installations waits for the fault too");
{
    var cl = FakeCluster.ThreeNodeS2d();
    cl.Faults = new() { ServerDown("S2N1") };
    cl.Local = "S2N1";
    var auto = Seen(Executor(cl).Run(Payload("S2N1", RunSteps.WaitHealthy, timeout: 300, mode: "auto", healthWait: wait3), "0.12.3.0", CancellationToken.None));
    Assert(auto.Result == StepResults.Failed && auto.Reason.Contains("Server.Down"), "an automatic run waits for the fault the same way");
    var fsFault = FakeCluster.FileServer();
    fsFault.FaultsNotRead = true;
    Assert(RunStep(fsFault, "FSN1", RunSteps.WaitHealthy, healthWait: wait3).Result == StepResults.Done, "a cluster without S2D has no Health Service: nothing to wait for");
}

var localized = FakeCluster.ThreeNodeS2d();
localized.FailedDiskNode = "S2N1";
localized.FailedDiskHealth = 0;
localized.FailedDiskCode = 2;
Assert(Wait(localized, wait3).Result == StepResults.Done, "decided by codes: a disk with code OK is fine whatever its name says");

// === what the checks before the next node ask for is waited for, never found out there ===
bool NextNodeGoes(FakeCluster c) => ClusterRunPlanner.Precheck(c.Read().Snapshot!, new PretendRequest("run-7", "S2N3", FakeCluster.S2dId, 3, 3, true, 120, 60), "S2N3").Checks
    .Where(x => x.Id is "pool" or "pool_disks" or "virtual_disks" or "storage_jobs" or "nodes_up" or "parts_read" or "health_service" or "health_faults"
        or "other_scale_units" or "target_scale_unit").All(x => x.Ok == true);
foreach (var (what, spoil, mend) in new (string, Action<FakeCluster>, Action<FakeCluster>)[]
{
    ("the pool Warning without a job", c => c.PoolHealth = 1, c => c.PoolHealth = 0),
    ("a pool disk Warning", c => { c.FailedDiskNode = "S2N1"; c.FailedDiskHealth = 1; c.FailedDiskCode = 2; }, c => c.FailedDiskNode = null),
    ("a pool disk with a predicted failure", c => { c.FailedDiskNode = "S2N1"; c.FailedDiskHealth = 0; c.FailedDiskCode = 5; }, c => c.FailedDiskNode = null),
})
{
    var stays = FakeCluster.ThreeNodeS2d();
    spoil(stays);
    var endless = RunStep(stays, "S2N2", RunSteps.WaitHealthy, timeout: 300, healthWait: wait3);
    Assert(!NextNodeGoes(stays) && endless.Result == StepResults.Failed, $"{what}: the next node would be refused, so the wait does not end ({endless.Result}: {endless.Reason})");
    var heals = FakeCluster.ThreeNodeS2d();
    spoil(heals);
    heals.OnRead = (n, c) => { if (n == 6) mend(c); };
    Assert(RunStep(heals, "S2N2", RunSteps.WaitHealthy, timeout: 900, healthWait: wait3).Result == StepResults.Done && heals.Reads >= 8 && NextNodeGoes(heals),
        $"{what}, then healthy: waited for, and the next node goes ({heals.Reads} reads)");
}

// === the wait for a healthy cluster also waits when its first read fails or another node is not Up yet ===
{
    var late = FakeCluster.ThreeNodeS2d();
    late.ReadFails = true;
    late.OnRead = (n, c) => c.ReadFails = n < 3;
    Assert(RunStep(late, "S2N2", RunSteps.WaitHealthy, healthWait: wait3) is { Result: "done", Before: not null }, "the first reads fail: not healthy yet, waited for");
    var joins = FakeCluster.ThreeNodeS2d();
    joins.Node("S2N1").State = 3;
    joins.OnRead = (n, c) => { if (n == 4) c.Node("S2N1").State = 0; };
    Assert(RunStep(joins, "S2N2", RunSteps.WaitHealthy, healthWait: wait3).Result == StepResults.Done, "another node still joining: waited for");
    var alone = FakeCluster.ThreeNodeS2d();
    alone.Node("S2N1").State = 1;
    Assert(RunStep(alone, "S2N2", RunSteps.WaitHealthy, timeout: 300, healthWait: wait3) is { Result: "failed" } al && al.Reason.Contains("S2N1 Down"), "another node stays Down: failed at the limit");
    var again2 = FakeCluster.ThreeNodeS2d();
    again2.Node("S2N2").State = 2;
    Assert(RunStep(again2, "S2N2", RunSteps.WaitHealthy, healthWait: wait3).Result == StepResults.Refused, "the node paused by someone: refused at once, no wait helps");
    var foreign = FakeCluster.ThreeNodeS2d();
    foreign.OnRead = (n, c) => c.ReadFails = n < 3;
    Assert(RunStep(foreign, "S2N2", RunSteps.WaitHealthy, clusterId: FakeCluster.FsId, healthWait: wait3).Result == StepResults.Refused, "readable at last, but another cluster: refused");
}

// === a storage job that starts between the checks and the click is waited for, as before the click ===
{
    var optimize = FakeCluster.ThreeNodeS2d();
    optimize.StorageJobs = 1;
    optimize.JobState = 2;
    var held = RunStep(optimize, "S2N2", RunSteps.Drain);
    Assert(held.Result == StepResults.Refused && optimize.Commands.Count == 0 && held.Checks.Where(c => c.Ok == false).All(c => c.Wait == true),
        "a storage job New right before the drain: refused, every failed check marked to wait for");
    var two = FakeCluster.ThreeNodeS2d();
    two.StorageJobs = 1;
    two.Node("S2N1").State = 1;
    Assert(RunStep(two, "S2N2", RunSteps.Drain).Checks.Any(c => c.Ok == false && c.Wait != true), "with a node Down too: not only storage, the run stops");
}

// === two storage jobs with one name: a stuck and a Suspended repair are still found ===
{
    HealthState After(Func<int, (int State, int Percent)[]> jobs, int minutes)
    {
        var watch = new ClusterHealthWatch(new HealthWaitSettings(), clock, "S2N2");
        var state = HealthState.Waiting;
        for (var m = 0; m <= minutes && state == HealthState.Waiting; m++)
            (state, _) = watch.Observe(FakeCluster.ThreeNodeS2d().Read().Snapshot! with
            {
                Jobs = SnapshotPart<StorageJobItem>.Of(jobs(m).Select(j => new StorageJobItem("Volume1-Repair", j.State, "-", j.State == 4, j.Percent, null, null)).ToArray()),
            }, clock + TimeSpan.FromMinutes(m));
        return state;
    }
    Assert(After(_ => new[] { (4, 10), (4, 50) }, 25) == HealthState.Failed, "two repairs of one name that do not move: stuck");
    Assert(After(m => new[] { (4, 10), (4, 50 + m) }, 25) == HealthState.Waiting, "one of them moves: waited for");
    Assert(After(_ => new[] { (5, 0), (5, 0) }, 6) == HealthState.Failed, "both Suspended with no disk in maintenance: does not go on");
    Assert(After(m => new[] { (5, 0), (4, m) }, 25) == HealthState.Waiting, "one Suspended while the other runs: waited for");
}

// === a role that is not Online where the step moved it: no end state ===
foreach (var (state, word) in new[] { (2, "Failed"), (1, "Offline"), (4, "Pending") })
{
    var d = FakeCluster.ThreeNodeS2d();
    d.OnRead = (n, c) => { if (n >= 2) c.Roles.Single(r => r.Name == "VM1").State = state; };
    var after = RunStep(d, "S2N2", RunSteps.Drain, timeout: 60);
    Assert(after.Result == StepResults.Failed && after.Reason.Contains($"VM1 {word}") && after.Drained!.Count == 1, $"drain: VM1 {word} on its new node, the restart must not come ({after.Reason})");
    var f = FakeCluster.ThreeNodeS2d();
    f.Roles.Single(r => r.Name == "VM1").Owner = "S2N3";
    f.OnRead = (n, c) => { if (n >= 2) c.Roles.Single(r => r.Name == "VM1").State = state; };
    Assert(RunStep(f, "S2N2", RunSteps.Failback, timeout: 60, roles: new() { new("VM1", 111, false, 0) }) is { Result: "failed" } fb2 && fb2.Reason.Contains($"VM1 {word}"), $"failback: VM1 {word} back on its node");
    var r9 = FakeCluster.ThreeNodeS2d();
    r9.OnRead = (n, c) => { if (n >= 2) c.Roles.Single(r => r.Name == "VM3").State = state; };
    Assert(RunStep(r9, "S2N2", RunSteps.Rebalance, timeout: 60) is { Result: "failed" } rb2 && rb2.Reason.Contains($"VM3 {word}"), $"rebalance: VM3 {word} on its first preferred owner");
}
{
    var brief = FakeCluster.ThreeNodeS2d();
    brief.OnRead = (n, c) => c.Roles.Single(r => r.Name == "VM1").State = n is 2 or 3 ? 4 : 0;
    Assert(RunStep(brief, "S2N2", RunSteps.Drain).Result == StepResults.Done, "drain: VM1 Pending for two reads, then Online: waited for");
    var off = FakeCluster.ThreeNodeS2d();
    off.Roles.Single(r => r.Name == "VM1").State = 1;
    Assert(RunStep(off, "S2N2", RunSteps.Drain).Result == StepResults.Done, "drain: a role that was Offline before stays Offline");
    var sick = FakeCluster.ThreeNodeS2d();
    sick.Roles.Single(r => r.Name == "VM1").State = 2;
    Assert(RunStep(sick, "S2N2", RunSteps.Drain) is { Result: "refused" } ill && ill.Reason.Contains("VM1") && sick.Commands.Count == 0,
        "a role Failed on the node already: refused before the drain, not after the restart");
    var blind = FakeCluster.ThreeNodeS2d();
    Assert(!ClusterStepRules.Done(RunSteps.Rebalance, blind.Read().Snapshot! with { Roles = SnapshotPart<ClusterRoleItem>.Failed("timed out") }, "S2N2").Done,
        "rebalance: the roles not read is no end state");
}

// === failback: every role the drain moved goes back - core groups too; nothing else moves ===
var fb = FakeCluster.ThreeNodeS2d();
fb.Roles.Single(r => r.Type == 123).Owner = "S2N1";   // the SDDC Group (GroupType 123, a core group, as the lab read it)
fb.Roles.Add(new FakeCluster.R { Name = "Available Storage", Owner = "S2N1", Type = 2, Core = true, State = 1 });
var fbDrain = RunStep(fb, "S2N1", RunSteps.Drain);
Assert(fbDrain.Drained!.Select(d => d.Name).SequenceEqual(new[] { "Cluster Group", "SDDC Group", "VM2", "Available Storage" })
    && fb.Roles.All(r => r.Owner != "S2N1"), "S2D-like: the drain moves every group of the node, core and SDDC too, and lists them");
fb.Node("S2N1").State = 0;
fb.Node("S2N1").Drain = 0;
var fbBack = RunStep(fb, "S2N1", RunSteps.Failback, roles: fbDrain.Drained);
Assert(fbBack.Result == StepResults.Done && fb.Roles.Where(r => r.Name is "Cluster Group" or "VM2" or "SDDC Group" or "Available Storage").All(r => r.Owner == "S2N1")
    && fb.Roles.Single(r => r.Name == "VM3").Owner == "S2N3" && fb.Roles.Single(r => r.Name == "VM1").Owner == "S2N2",
    "S2D-like failback: all four back on S2N1 (the offline group goes back offline); VM1 and VM3, never on S2N1, do not move");
Assert(fb.Commands.Skip(1).First().Split('\n').SequenceEqual(new[]
    {
        "Move-ClusterGroup -Name 'Cluster Group' -Node 'S2N1' -ErrorAction Stop | Out-Null",
        "Move-ClusterGroup -Name 'SDDC Group' -Node 'S2N1' -ErrorAction Stop | Out-Null",
        "Move-ClusterVirtualMachineRole -Name 'VM2' -Node 'S2N1' -MigrationType Live -ErrorAction Stop | Out-Null",
        "Move-ClusterGroup -Name 'Available Storage' -Node 'S2N1' -ErrorAction Stop | Out-Null",
    }), "failback: one move per drained role, a VM live, every other group with Move-ClusterGroup, each with -ErrorAction Stop");
var fsCore = FakeCluster.FileServer();
var fsCoreDrain = RunStep(fsCore, "FSN2", RunSteps.Drain);
fsCore.Node("FSN2").State = 0;
Assert(fsCoreDrain.Drained!.Single().Name == "Cluster Group" && RunStep(fsCore, "FSN2", RunSteps.Failback, roles: fsCoreDrain.Drained).Result == StepResults.Done
    && fsCore.Roles.Single(r => r.Name == "Cluster Group").Owner == "FSN2" && fsCore.Roles.Single(r => r.Name == "FS-DATA").Owner == "FSN1",
    "file-server-like: the core group drained from node 2 goes back to it; the file server role (on node 1) stays");
FakeCluster Drained(Action<FakeCluster> change)
{
    var c = FakeCluster.ThreeNodeS2d();
    RunStep(c, "S2N2", RunSteps.Drain);
    c.Node("S2N2").State = 0;
    c.Node("S2N2").Drain = 0;
    change(c);
    return c;
}
var vm1 = new List<DrainedRole> { new("VM1", 111, false, 0) };
var failedRole = Drained(c => c.Roles.Single(r => r.Name == "VM1").State = 2);
Assert(RunStep(failedRole, "S2N2", RunSteps.Failback, roles: vm1) is { Result: "refused" } fr && fr.Reason.StartsWith("VM1 can go back: its state: Failed")
    && failedRole.Commands.Count == 1, "a drained role Failed: failback refused with the reason, nothing moved");
var offline = Drained(c => c.Roles.Single(r => r.Name == "VM1").State = 1);
Assert(RunStep(offline, "S2N2", RunSteps.Failback, roles: vm1).Result == StepResults.Refused, "Online before the drain, Offline now: refused");
var notOwner = Drained(c => c.Roles.Single(r => r.Name == "VM1").PossibleOwners = new() { "S2N1", "S2N3" });
Assert(RunStep(notOwner, "S2N2", RunSteps.Failback, roles: vm1) is { Result: "refused" } no && no.Reason.Contains("S2N2 not a possible owner of VM1 resource"),
    "the node no longer a possible owner: refused with the reason");
var gone = Drained(c => c.Roles.RemoveAll(r => r.Name == "VM1"));
Assert(RunStep(gone, "S2N2", RunSteps.Failback, roles: vm1) is { Result: "refused" } gr && gr.Reason.Contains("not found: VM1"), "a drained role that no longer exists: refused");
var unknownRoles = Drained(_ => { });
Assert(RunStep(unknownRoles, "S2N2", RunSteps.Failback) is { Result: "refused" } ur && ur.Reason.Contains("The roles the drain moved are known"),
    "the drained roles not sent: refused (unknown is never fine)");
Assert(RunStep(Drained(_ => { }), "S2N2", RunSteps.Failback, roles: new()) is { Result: "skipped" } sr && sr.Reason == "no role was drained from the node",
    "nothing was drained: failback skipped");
Assert(ClusterStepRules.Manual(RunSteps.Failback, "S2N1", true, fbDrain.Drained).Continue.Contains("Move-ClusterGroup -Name 'Cluster Group' -Node 'S2N1'"),
    "the manual commands of a stop at failback: the moves of the drained roles");

// === C11: PowerShell - no profile, no prompts, errors stop, language mode, time limit, output and error kept apart ===
var args0 = ClusterActions.Arguments("Suspend-ClusterNode -Name 'S2N2' -Drain -Wait -ErrorAction Stop | Out-Null");
Assert(args0.Take(5).SequenceEqual(new[] { "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass" }) && args0[5] == "-Command"
    && args0[6].StartsWith("$ErrorActionPreference = 'Stop'; ") && args0[6].Contains("if ($ExecutionContext.SessionState.LanguageMode -ne 'FullLanguage') { exit 97 }; Suspend-ClusterNode"),
    "powershell.exe: -NoProfile -NonInteractive, errors stop, the language-mode guard before the command");
foreach (var step in new[] { RunSteps.Drain, RunSteps.Resume })
    Assert(ClusterStepRules.Command(step, FakeCluster.ThreeNodeS2d().Read().Snapshot!, "S2N2", out _)!.Contains("-ErrorAction Stop"), $"{step}: -ErrorAction Stop");
var locked = FakeCluster.ThreeNodeS2d();
locked.ExitCode = ClusterActions.LanguageModeExit;
locked.ErrorText = "";
Assert(RunStep(locked, "S2N2", RunSteps.Drain) is { Result: "failed" } lk && lk.Reason.StartsWith("PowerShell is locked down on the node") && lk.ExitCode == 97,
    "PowerShell not in FullLanguage on the node: exit 97, the step fails with that reason (no text parsed)");
var german = FakeCluster.ThreeNodeS2d();
german.ExitCode = 1;
german.ErrorText = "Suspend-ClusterNode : Der Clusterknoten befindet sich nicht in einem Zustand, der dies zulässt.";
Assert(RunStep(german, "S2N2", RunSteps.Drain) is { Result: "failed" } de && de.Reason.StartsWith("the command failed (exit 1): Suspend-ClusterNode : Der Clusterknoten")
    && de.Error == german.ErrorText && de.Output == null, "a localized error: decided by the exit code, the error output kept as it is (apart from the output)");
var slow = FakeCluster.ThreeNodeS2d();
slow.TimesOut = true;
Assert(RunStep(slow, "S2N2", RunSteps.Drain, timeout: 300) is { Result: "failed" } tl && tl.Reason.StartsWith("the command did not finish within its time limit")
    && tl.Output == "partial output", "the step's time limit: the command is stopped, the step fails, the output so far kept");

// === the guard ===
var fresh = new ClusterRestartPermit("run-7", "S2N2", clock, true, 0, true, 6, 6);
Assert(ClusterRestartGuard.Decide(member, RestartCaller.ClusterRun, null, clock, "S2N2") is { } g1 && g1.StartsWith("Restart refused"), "guard: a cluster run without a permit is refused");
Assert(ClusterRestartGuard.Decide(member, RestartCaller.ClusterRun, fresh, clock + TimeSpan.FromSeconds(121), "S2N2") is { } g2 && g2.Contains("at most 120 s"), "guard: a permit read over 120 s ago is refused");
Assert(ClusterRestartGuard.Decide(member, RestartCaller.ClusterRun, fresh, clock, "S2N1") is { } g3 && g3.Contains("it is for S2N2"), "guard: a permit for another node is refused");
Assert(ClusterRestartGuard.Decide(member, RestartCaller.ClusterRun, fresh with { Paused = false }, clock, "S2N2") != null, "guard: not paused - refused");
Assert(ClusterRestartGuard.Decide(member, RestartCaller.ClusterRun, fresh with { RolesOwned = 1 }, clock, "S2N2") != null, "guard: owns a role - refused");
Assert(ClusterRestartGuard.Decide(member, RestartCaller.ClusterRun, fresh with { DisksInMaintenance = 5 }, clock, "S2N2") != null, "guard: S2D disks not all in maintenance - refused");
Assert(ClusterRestartGuard.Decide(member, RestartCaller.ClusterRun, fresh with { S2d = null }, clock, "S2N2") != null, "guard: S2D unknown - refused");
foreach (var caller in Enum.GetValues<RestartCaller>().Where(c => c != RestartCaller.ClusterRun))
    Assert(ClusterRestartGuard.Decide(member, caller, fresh, clock, "S2N2") is { } g && g.StartsWith("Restart refused: this machine is a node"),
        $"guard: {caller} with a permit is still refused (only a cluster run's restart step)");

// === the payload ===
var any = FakeCluster.ThreeNodeS2d();
Assert(Seen(Executor(any).Run(Payload("S2N2", RunSteps.Drain, mode: "pretend"), null, CancellationToken.None)).Result == StepResults.Refused, "a step job in pretend mode: refused");
Assert(Seen(Executor(any).Run(Payload("S2N2", RunSteps.Install), null, CancellationToken.None)).Result == StepResults.Refused, "install is not an agent step: refused");
Assert(Seen(Executor(any).Run("{not json", null, CancellationToken.None)).Result == StepResults.Refused && any.Commands.Count == 0, "an unreadable payload: refused");
var quoted = FakeCluster.ThreeNodeS2d();
quoted.Nodes.Add(new FakeCluster.N { Name = "N'X" });
Assert(ClusterStepRules.Command(RunSteps.Drain, quoted.Read().Snapshot!, "N'X", out _) == "Suspend-ClusterNode -Name 'N''X' -Drain -Wait -ErrorAction Stop | Out-Null",
    "a name with a quote is quoted, never run as code");

// === the fresh pretend before a click (PretendRequest.From) shows the step's own checks ===
var pre = FakeCluster.ThreeNodeS2d();
RunStep(pre, "S2N2", RunSteps.Drain);
var from = ClusterRunPlanner.Evaluate(pre.Read().Snapshot!, new PretendRequest("run-7", "S2N2", FakeCluster.S2dId, 2, 3, false, 120, 60, RunSteps.MaintenanceOn), "S2N2");
Assert(from.From == RunSteps.MaintenanceOn && from.Steps[0].Step == RunSteps.MaintenanceOn && from.Steps[0].Decision == RunDecisions.WouldDo
    && from.Steps[0].Checks.Select(c => c.Id).Take(ClusterStepRules.Preconditions(RunSteps.MaintenanceOn, pre.Read().Snapshot!, "S2N2", FakeCluster.S2dId, "S2N2").Count)
        .SequenceEqual(ClusterStepRules.Preconditions(RunSteps.MaintenanceOn, pre.Read().Snapshot!, "S2N2", FakeCluster.S2dId, "S2N2").Select(c => c.Id)),
    "pretend from maintenance_on: the same checks the agent makes before the step");
var fromRestart = ClusterRunPlanner.Evaluate(pre.Read().Snapshot!, new PretendRequest("run-7", "S2N2", FakeCluster.S2dId, 2, 3, false, 120, 60, RunSteps.Restart), "S2N2");
Assert(fromRestart.StopStep == RunSteps.Restart && fromRestart.StopReason!.Contains("0 of 6"), "pretend from restart before maintenance: would stop, says why");
Assert(fromRestart.ManualContinue.Contains("Restart-Computer -ComputerName 'S2N2' -Force")
    && fromRestart.ManualRollback.Contains("Get-StorageFaultDomain -Type StorageScaleUnit | Where-Object FriendlyName -eq 'S2N2' | Disable-StorageMaintenanceMode")
    && fromRestart.ManualRollback.Last() == "Resume-ClusterNode -Name 'S2N2' -Failback Immediate",
    "pretend from a step: the manual commands to continue or roll back when the run stops there (text)");

var preFb = FakeCluster.ThreeNodeS2d();
var preFbDrain = RunStep(preFb, "S2N1", RunSteps.Drain);
preFb.Node("S2N1").State = 0;
var fromFailback = ClusterRunPlanner.Evaluate(preFb.Read().Snapshot!, new PretendRequest("run-7", "S2N1", FakeCluster.S2dId, 1, 3, false, 120, 60,
    RunSteps.Failback, Drained: preFbDrain.Drained), "S2N1");
Assert(fromFailback.Steps[0] is { Step: RunSteps.Failback, Decision: RunDecisions.WouldDo } fs0
    && fs0.Command == "Move-ClusterGroup -Name 'Cluster Group' -Node 'S2N1' -ErrorAction Stop | Out-Null\nMove-ClusterVirtualMachineRole -Name 'VM2' -Node 'S2N1' -MigrationType Live -ErrorAction Stop | Out-Null"
    && fs0.Checks.Any(c => c.Id == "role_owner:VM2" && c.Ok == true) && fromFailback.ManualContinue.Contains("Move-ClusterGroup -Name 'Cluster Group' -Node 'S2N1'"),
    "pretend from failback (before the click): the drained roles, the agent's own checks and commands");

// === the job route: cluster_step has its own path, before any pre/post script or the script runner ===
var repo = AppContext.BaseDirectory;
while (!File.Exists(Path.Combine(repo, "src/OctofleetAgent.Service/JobPoller.cs")))
    repo = Path.GetDirectoryName(repo)!;
var poller = File.ReadAllText(Path.Combine(repo, "src/OctofleetAgent.Service/JobPoller.cs"));
Assert(poller.IndexOf("ExecuteClusterStepAsync(baseUrl, job, ct)", StringComparison.Ordinal) is > 0 and var at
    && at < poller.IndexOf("job.PreScript", StringComparison.Ordinal) && poller.Contains("RestartCaller.ClusterRun, _clusterRunLogger, out _, permit)"),
    "JobPoller: cluster_step before any pre/post script; its restart goes through the guard with the permit");
Assert(poller.Contains("await ReportClusterResultAsync(baseUrl, result, ct);") && poller.Contains("await ReportClusterResultAsync(baseUrl, result, reportCt ?? ct);"),
    "JobPoller: the results of cluster pretend and step jobs are sent again while the server is away");

// === the server away (a restart, the live migration of its VM): the result is sent again, bounded ===
async Task<(bool Sent, int Tries, List<TimeSpan> Pauses, List<string> Lines)> Send(params int?[] answers)
{
    var tries = 0;
    var pauses = new List<TimeSpan>();
    var lines = new List<string>();
    var sent = await ClusterResultRetry.SendAsync(() => Task.FromResult(answers[Math.Min(tries++, answers.Length - 1)]),
        (p, _) => { pauses.Add(p); return Task.CompletedTask; }, lines.Add, CancellationToken.None);
    return (sent, tries, pauses, lines);
}
var away = await Send(null, null, 502, 503, 200);
Assert(away.Sent && away.Tries == 5 && away.Pauses.Select(p => (int)p.TotalSeconds).SequenceEqual(new[] { 5, 10, 20, 30 })
    && away.Lines.Last() == "result sent on try 5", "no answer, 502, 503, then 200: sent on the 5th try, pauses 5/10/20/30 s");
var refusedResult = await Send(404);
Assert(!refusedResult.Sent && refusedResult.Tries == 1 && refusedResult.Lines.Single().Contains("not sent again"), "a 404: final, not sent again");
var lost = await Send(new int?[] { null });
Assert(!lost.Sent && lost.Tries == ClusterResultRetry.Pauses.Length + 1 && lost.Pauses.Sum(p => p.TotalSeconds) == 1025
    && lost.Lines.Last().Contains("given up"), "the server away for good: 11 tries over 17 min, then given up (the run's time limit stops it)");
Assert(ClusterResultRetry.Again(429) && ClusterResultRetry.Again(408) && !ClusterResultRetry.Again(400) && !ClusterResultRetry.Again(401),
    "429 and 408 again; 400 and 401 not");

var restartSource = File.ReadAllText(Path.Combine(repo, "src/OctofleetAgent.Service/SystemRestart.cs"));
Assert(restartSource.Contains("if (RefusedOnCluster(caller, logger, permit) is { } refusal)"), "SystemRestart asks the guard with the permit right before the call");

// === round 3: the update check after the restart (update_check) ===
var upd = new FakeUpdates();
UpdateState State(string? build, bool? pending, string[]? installed, string[]? pendingKbs, string? error = null) => new()
{
    Build = build, RestartPending = pending, RestartReasons = pending == true ? new() { "Windows Update: RebootRequired" } : new(),
    Source = "WSUS https://wsus.example.test:8531",
    InstalledKbs = installed == null ? null : new HashSet<string>(installed, StringComparer.OrdinalIgnoreCase),
    PendingKbs = pendingKbs == null ? null : new HashSet<string>(pendingKbs, StringComparer.OrdinalIgnoreCase), ScanError = error, ScanSeconds = 42.5,
};
var req = new UpdateCheckRequest("20348.2849", new() { "KB5044281", "kb5044099" }, new() { "KB5044281", "KB5044099", "KB5044500" }, 1800);
bool? Ok(List<RunCheck> checks, string id) => checks.Single(c => c.Id == id).Ok;
var good = UpdateCheckRules.Checks(req, State("20348.2966", false, new[] { "KB5044281", "KB5044099" }, new string[0]));
Assert(good.All(c => c.Ok != false) && good.Single(c => c.Id == "build_raised").Value == "20348.2849 -> 20348.2966 (KB5044281, KB5044099)",
    "update check: raised build, every KB present, nothing pending, no restart pending - all ok; the build before -> after");
Assert(Ok(UpdateCheckRules.Checks(req, State("20348.2849", false, new[] { "KB5044281", "KB5044099" }, new string[0])), "build_raised") == false,
    "update check: the build not raised -> failed");
Assert(Ok(UpdateCheckRules.Checks(req, State("20348.2966", false, null, new string[0])), "build_raised") == true
    && Ok(UpdateCheckRules.Checks(req, State("20348.2966", false, null, new string[0])), "installed_present") == false,
    "update check: the installed updates not read -> failed (unknown is never fine)");
var missingKb = UpdateCheckRules.Checks(req, State("20348.2966", false, new[] { "KB5044281" }, new string[0]));
Assert(Ok(missingKb, "installed_present") == false && missingKb.Single(c => c.Id == "installed_present").Value == "missing: KB5044099",
    "update check: an installed KB missing -> failed, named");
Assert(Ok(UpdateCheckRules.Checks(req, State("20348.2966", true, new[] { "KB5044281", "KB5044099" }, new string[0])), "restart_pending_now") == false
    && Ok(UpdateCheckRules.Checks(req, State("20348.2966", null, new[] { "KB5044281", "KB5044099" }, new string[0])), "restart_pending_now") == false,
    "update check: a restart still pending, or not read -> failed");
var stillPending = UpdateCheckRules.Checks(req, State("20348.2966", false, new[] { "KB5044281", "KB5044099" }, new[] { "KB5044500" }));
Assert(Ok(stillPending, "nothing_pending") == false && stillPending.Single(c => c.Id == "nothing_pending").Value == "still pending: KB5044500",
    "update check: an approved update still pending -> failed");
var scanError = UpdateCheckRules.Checks(req, State("20348.2966", false, new[] { "KB5044281", "KB5044099" }, null, "the Windows Update search did not finish within 1800 s"));
Assert(Ok(scanError, "scan") == false && Ok(scanError, "nothing_pending") == false, "update check: a scan error (time limit) -> failed");
var restartOnly = UpdateCheckRules.Checks(new UpdateCheckRequest("20348.2849", new(), new(), 600, true), State("20348.2849", false, new string[0], new string[0]));
Assert(Ok(restartOnly, "build_raised") == null && restartOnly.All(c => c.Ok != false), "update check, restart only: the build is information, the rest ok");
// R3-1 (2026-12-19): the build must rise only for an OS cumulative update; any other update is confirmed per KB and by no
// restart pending - an unchanged build is then information, never a failure, and never a pass for a missing KB
var dotnetOnly = new UpdateCheckRequest("20348.2849", new() { "KB5044099" }, new() { "KB5044099" }, 1800, Cumulative: new());
var dn = UpdateCheckRules.Checks(dotnetOnly, State("20348.2849", false, new[] { "KB5044099" }, new string[0]));
Assert(Ok(dn, "build_raised") == null && dn.Single(c => c.Id == "build_raised").Expected == "- (no OS cumulative update installed)" && dn.All(c => c.Ok != false),
    "R3-1: only a .NET update installed: the build is information, the KB present and no restart pending decide");
Assert(Ok(UpdateCheckRules.Checks(dotnetOnly, State("20348.2849", false, new string[0], new string[0])), "installed_present") == false
    && Ok(UpdateCheckRules.Checks(dotnetOnly, State("20348.2849", true, new[] { "KB5044099" }, new string[0])), "restart_pending_now") == false,
    "R3-1: no build check, but the KB missing or a restart still pending -> failed");
var withCu = new UpdateCheckRequest("20348.2849", new() { "KB5044281", "KB5044099" }, new() { "KB5044281" }, 1800, Cumulative: new() { "kb5044281" });
Assert(Ok(UpdateCheckRules.Checks(withCu, State("20348.2849", false, new[] { "KB5044281", "KB5044099" }, new string[0])), "build_raised") == false
    && Ok(UpdateCheckRules.Checks(withCu, State("20348.2966", false, new[] { "KB5044281", "KB5044099" }, new string[0])), "build_raised") == true,
    "R3-1: a cumulative update among them: the build must rise");
Assert(Ok(UpdateCheckRules.Checks(req, State("20348.2849", false, new[] { "KB5044281", "KB5044099" }, new string[0])), "build_raised") == false,
    "R3-1: the server did not say which are cumulative: every installed KB counts (fail safe)");
var cuPayload = $"{{\"runId\":\"run-7\",\"mode\":\"confirm\",\"node\":\"S2N2\",\"clusterId\":\"{FakeCluster.S2dId}\",\"step\":\"update_check\",\"updateCheck\":{{\"buildBefore\":\"20348.2849\",\"installed\":[\"KB5044099\"],\"approved\":[],\"cumulative\":[]}}}}";
Assert(ClusterStepExecutor.Parse(cuPayload, out _) is { UpdateCheck.Cumulative.Count: 0 }
    && ClusterStepExecutor.Parse(cuPayload.Replace(",\"cumulative\":[]", ""), out _) is { UpdateCheck.Cumulative: null },
    "R3-1: the payload's cumulative list is read (empty: none; absent: not known)");
Assert(UpdateCheckRules.CompareBuild("20348.10", "20348.9") > 0 && UpdateCheckRules.CompareBuild("26100.1", "20348.9999") > 0
    && UpdateCheckRules.CompareBuild("x", "20348.1") == null && UpdateCheckRules.Kb(" kb5044281 ") == "KB5044281" && UpdateCheckRules.Kb("5044281") == "KB5044281"
    && UpdateCheckRules.Kb("KB50x") == null, "builds compared as numbers (2849 < 10000), KB IDs normalised");

string CheckPayload(object? updateCheck) => JsonSerializer.Serialize(new { runId = "run-7", node = "S2N2", clusterId = FakeCluster.S2dId, step = RunSteps.UpdateCheck,
    attempt = 1, timeoutSeconds = 1900, pollSeconds = 15, mode = "confirm", updateCheck });
var uc = FakeCluster.ThreeNodeS2d();
uc.Local = "S2N2";
upd.State = State("20348.2966", false, new[] { "KB5044281", "KB5044099" }, new string[0]);
var withUpdates = new ClusterStepExecutor(uc, uc, _ => null, (p, _) => clock += p, () => clock, (l, line) => logs.Add($"[{l}] {line}")) { Updates = upd };
var ucPayload = new { buildBefore = "20348.2849", installed = new[] { "KB5044281", "KB5044099" }, approved = new[] { "KB5044281" }, scanSeconds = 1800 };
var ucDone = Seen(withUpdates.Run(CheckPayload(ucPayload), "0.12.3.0", CancellationToken.None));
Assert(ucDone.Result == StepResults.Done && upd.LastLimit == TimeSpan.FromSeconds(1800) && uc.Commands.Count == 0
    && ucDone.UpdateValues![0] == "build: 20348.2849 -> 20348.2966" && ucDone.Checks.Any(c => c.Id == "others_up") && ucDone.Checks.Any(c => c.Id == "build_raised"),
    "update_check step: the scan within its limit, no command run, the values before -> after, done");
upd.State = State("20348.2849", false, new[] { "KB5044281", "KB5044099" }, new string[0]);
var ucFail = Seen(withUpdates.Run(CheckPayload(ucPayload), "0.12.3.0", CancellationToken.None));
Assert(ucFail.Result == StepResults.Failed && ucFail.Reason.Contains("the roles are not moved back")
    && ucFail.ManualContinue.Any(l => l.Contains("CurrentBuildNumber, UBR")) && ucFail.ManualRollback.All(l => l.StartsWith("Get-")),
    "update_check: the build not raised fails the step - the roles stay, the manual commands to check and move them back");
// a staged run compares the cumulative updates that wait for the restart: the healthy wait reports them (null: not read)
string RollupsOf(List<string>? rollups)
{
    var node = FakeCluster.ThreeNodeS2d();
    node.Local = "S2N2";
    var reader = new FakeUpdates { State = new() { Build = "20348.2849", RestartPending = true, PendingRollups = rollups } };
    var own = DateTimeOffset.UnixEpoch;  // not the shared clock: the texts fixture below holds its times
    var executor = new ClusterStepExecutor(node, node, _ => null, (p, _) => own += p, () => own, (l, line) => logs.Add($"[{l}] {line}")) { Updates = reader };
    var done = executor.Run(Payload("S2N2", RunSteps.WaitHealthy, timeout: 3600), "0.12.3.0", CancellationToken.None);
    return done.Result + " " + (done.PendingRollups == null ? "not read" : string.Join(",", done.PendingRollups) + ".");
}
Assert(RollupsOf(new() { "Package_for_RollupFix~x~amd64~~20348.2966.1.1" }) == "done Package_for_RollupFix~x~amd64~~20348.2966.1.1."
    && RollupsOf(new()) == "done ." && RollupsOf(null) == "done not read", "wait_healthy reports the cumulative updates that wait for the restart");
var noReader = Seen(Executor(uc).Run(CheckPayload(ucPayload), "0.12.3.0", CancellationToken.None));
var noRequest = Seen(withUpdates.Run(CheckPayload(null), "0.12.3.0", CancellationToken.None));
Assert(noReader.Result == StepResults.Refused && noRequest.Result == StepResults.Refused, "update_check without a reader or without the server's values: refused");
uc.Node("S2N2").State = 2;
var ucPaused = Seen(withUpdates.Run(CheckPayload(ucPayload), "0.12.3.0", CancellationToken.None));
Assert(ucPaused.Result == StepResults.Refused && upd.Scans == 2, "update_check: the node not Up -> refused before any scan");
uc.Node("S2N2").State = 0;

// the confirmed run's check before the drain: nothing to install and no restart pending -> not touched; unknown -> stop.
// The node's own values as the pretend run needs them for its cluster checks (Q1: the same checks before the drain)
NodeLocalReport Calm(bool? restartPending) => new()
{
    ReadAt = "2026-12-19T09:00:00.000Z", TotalMb = 262144, FreeMb = 131072, Vms = new(), HyperV = true, Exchange = false,
    Policy = new PowerShellPolicy { Locked = false, Reason = "full language mode" }, RestartPending = restartPending,
    Build = "20348.2849", BuildNumber = 20348, Ubr = 2849, UpdateSource = "Windows Update", AutoInstall = false, AutoUpdate = "AUOptions 3",
};
var calmSnap = uc.Read().Snapshot! with { Local = Calm(false) };
var untouchedReport = ClusterRunPlanner.Evaluate(calmSnap, new PretendRequest("run-7", "S2N2", FakeCluster.S2dId, 2, 3, false, 120, 60, RunSteps.Drain, new()), "S2N2");
var untouchedSteps = untouchedReport.Steps.Skip(1).ToList();
Assert(untouchedReport.Untouched == true && untouchedReport.StopStep == null && untouchedSteps.All(s => s.Decision == RunDecisions.Skip)
    && untouchedSteps[0].Step == RunSteps.Drain && untouchedSteps[0].Reason.StartsWith("nothing to install and no restart pending"),
    "before the drain: nothing to do -> every step skipped, not touched");
Assert(untouchedReport.Steps[0] is { Step: RunSteps.Precheck, Decision: RunDecisions.WouldDo } pc && pc.Checks.Count(c => c.Ok == true) >= 10 && pc.Action.StartsWith("checks only - the node is not touched", StringComparison.Ordinal)
    , "Q1: before the drain the untouched node's cluster checks are read first (as in the pretend run): " + untouchedReport.Steps[0].Action + " / " + string.Join(",", untouchedReport.Steps[0].Checks.Where(c => c.Ok != true).Select(c => c.Id)));
Assert(untouchedSteps.All(s => s.Action == "skipped - not touched" && s.Command == null),
    "C4-2: before the drain, a node not touched: every step reads \"skipped - not touched\", never what it would have done");
var unknownPending = ClusterRunPlanner.Evaluate(uc.Read().Snapshot! with { Local = Calm(null) },
    new PretendRequest("run-7", "S2N2", FakeCluster.S2dId, 2, 3, false, 120, 60, RunSteps.Drain, new()), "S2N2");
Assert(unknownPending.StopStep == RunSteps.Drain && unknownPending.Untouched == null
    && unknownPending.Steps.Single(s => s.Step == RunSteps.Drain).Checks.Any(c => c.Id == "restart_pending" && c.Ok == false),
    "before the drain: nothing to install and a pending restart not read -> the drain would stop");
var restartOnlyPlan = ClusterRunPlanner.Evaluate(uc.Read().Snapshot! with { Local = Calm(true) },
    new PretendRequest("run-7", "S2N2", FakeCluster.S2dId, 2, 3, false, 120, 60, RunSteps.Drain, new()), "S2N2");
Assert(restartOnlyPlan.Untouched == null && restartOnlyPlan.Steps.Single(s => s.Step == RunSteps.Drain).Decision == RunDecisions.WouldDo, "before the drain: a restart pending -> the node goes through (restart only)");

// Q1 (2026-12-19): an untouched node with a failing cluster check STOPS - in the pretend run and before the confirmed
// drain alike, with the same check; a touched node too. Parity: the same snapshot gives the same stop in both modes.
PretendRequest Confirmed() => new("run-7", "S2N2", FakeCluster.S2dId, 2, 3, false, 120, 60, RunSteps.Drain, new());
PretendRequest Pretended() => new("run-7", "S2N2", FakeCluster.S2dId, 2, 3, false, 120, 60, null, new());
uc.Node("S2N3").State = 1;   // another node Down
foreach (var (pending, what) in new[] { (false, "untouched"), (true, "touched (restart pending)") })
{
    var snap = uc.Read().Snapshot! with { Local = Calm(pending) };
    var real = ClusterRunPlanner.Evaluate(snap, Confirmed(), "S2N2");
    var pretend = ClusterRunPlanner.Evaluate(snap, Pretended(), "S2N2");
    string Failed(NodeRunReport r) => string.Join(",", r.Steps.Single(x => x.Step == RunSteps.Precheck).Checks.Where(c => c.Ok == false).Select(c => c.Id));
    Assert(real.StopStep == RunSteps.Precheck && pretend.StopStep == RunSteps.Precheck && Failed(real) == Failed(pretend) && Failed(real).Contains("nodes_up")
        && real.Untouched == (pending ? null : true) && pretend.Untouched == (pending ? null : true)
        && real.Steps.Where(x => x.Step != RunSteps.Precheck).All(x => x.Decision == RunDecisions.NotReached && x.Reason == "not reached: the run would stop at precheck"),
        $"Q1: {what} node, another node Down: stops at the check in the confirmed run as in the pretend run ({Failed(real)} / {Failed(pretend)})");
}
uc.Node("S2N3").State = 0;
// a check only the pretend run's precheck had (Exchange installed): the confirmed run stops on it too now
var exchangeSnap = uc.Read().Snapshot! with { Local = Calm(true) };
exchangeSnap.Local!.Exchange = true;
var exReal = ClusterRunPlanner.Evaluate(exchangeSnap, Confirmed(), "S2N2");
var exPretend = ClusterRunPlanner.Evaluate(exchangeSnap, Pretended(), "S2N2");
Assert(exReal.StopStep == RunSteps.Precheck && exPretend.StopStep == RunSteps.Precheck
    && exReal.Steps[0].Checks.Single(c => c.Id == "exchange").Ok == false, "Q1: Exchange installed: both modes stop at the same check");
// a later step's preview (from maintenance_on on) reads only that step's own checks, as before
Assert(ClusterRunPlanner.Evaluate(uc.Read().Snapshot! with { Local = Calm(true) }, Confirmed() with { From = RunSteps.MaintenanceOn }, "S2N2").Steps
    .All(x => x.Step != RunSteps.Precheck), "Q1: the cluster checks are read before the drain only, not before every step");
Assert(ClusterStepRules.AgentSteps.Contains(RunSteps.UpdateCheck) && !ClusterStepRules.Changing.Contains(RunSteps.UpdateCheck),
    "update_check is the agent's, and needs no click (it changes nothing)");

// === round 3: a step in the background - the stop reaches it within one poll ===
var bg = new ClusterBackgroundStep();
var neverHealthy = FakeCluster.ThreeNodeS2d();
neverHealthy.Local = "S2N2";
neverHealthy.StartRepair(1000000);
var realClock = new ClusterStepExecutor(neverHealthy, neverHealthy, _ => null, (pause, token) => token.WaitHandle.WaitOne(TimeSpan.FromMilliseconds(50)),
    () => DateTimeOffset.UtcNow, (l, line) => logs.Add($"[{l}] {line}")) { CancelledBecause = () => bg.CancelReason("run-7") };
StepResult? bgResult = null;
var waitPayload = Payload("S2N2", RunSteps.WaitHealthy, timeout: 3600);
Assert(ClusterBackgroundStep.RunsInBackground(waitPayload) && ClusterBackgroundStep.RunsInBackground(CheckPayload(ucPayload))
    && !ClusterBackgroundStep.RunsInBackground(Payload("S2N2", RunSteps.Drain)) && !ClusterBackgroundStep.RunsInBackground("{broken"),
    "wait_healthy and update_check run in the background, the changing steps do not");
var startedBg = bg.TryStart("run-7", "S2N2", RunSteps.WaitHealthy, "i-1", DateTimeOffset.UtcNow, CancellationToken.None,
    token => { bgResult = Seen(realClock.Run(waitPayload, "0.12.3.0", token)); return Task.CompletedTask; }, out _);
Thread.Sleep(200);
Assert(startedBg && bg.Busy!.StartsWith("run run-7: wait_healthy of S2N2 since ") && bg.Holds("powershell") && bg.Holds("patch_install") && bg.Holds("reboot")
    && bg.Holds(null) && !bg.Holds("inventory") && !bg.Holds("patch_scan") && !bg.Holds("cluster_pretend") && !bg.Holds(ClusterBackgroundStep.CancelCommandType),
    "while it waits: jobs that change the node are held, read-only ones and the cancel are not");
Assert(!bg.TryStart("run-8", "S2N1", RunSteps.WaitHealthy, "i-2", DateTimeOffset.UtcNow, CancellationToken.None, _ => Task.CompletedTask, out var busyNow)
    && busyNow == "run run-7: wait_healthy of S2N2", "a second background step is refused");
Assert(!bg.Cancel("run-8", "x").Cancelled, "a cancel for another run cancels nothing");
var stopWatch = Stopwatch.StartNew();
var cancel = bg.Cancel("run-7", "the run was stopped");
var ended = bg.Current.Wait(TimeSpan.FromSeconds(5));
stopWatch.Stop();
Assert(cancel.Cancelled && ended && stopWatch.ElapsedMilliseconds < 2000 && bgResult?.Result == StepResults.Cancelled
    && bgResult.Reason == "cancelled by the run's stop (the run was stopped); the node is left as it is" && bgResult.ManualContinue.Count > 0,
    $"the stop (cluster_cancel) ends the wait at once ({stopWatch.ElapsedMilliseconds} ms, {bgResult?.Result}: {bgResult?.Reason}): cancelled, the node left as it is, the manual commands");
Assert(bg.Busy == null && !bg.Holds("powershell") && !bg.Cancel("run-7", "again").Cancelled, "after it: nothing held, nothing left to cancel");

// === round 3: values in InvariantCulture, whatever the machine's language (fi-FI writes times as 09.00.00) ===
var culture = System.Globalization.CultureInfo.CurrentCulture;
System.Globalization.CultureInfo.CurrentCulture = new System.Globalization.CultureInfo("fi-FI");
try
{
    var fiCluster = FakeCluster.ThreeNodeS2d();
    var fi = RunStep(fiCluster, "S2N2", RunSteps.Drain);
    Assert(fi.Log.Count > 0 && System.Text.RegularExpressions.Regex.IsMatch(fi.Log[0], @"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z ")
        && System.Text.RegularExpressions.Regex.IsMatch(fi.After!.ReadAt, @"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        && UpdateCheckRules.Values(req, State("20348.2966", false, new string[0], new string[0]))[3].En.EndsWith("42.5 s", StringComparison.Ordinal),
        "fi-FI: log times, read-at and the scan seconds in InvariantCulture");
}
finally
{
    System.Globalization.CultureInfo.CurrentCulture = culture;
}

// === cost ===
var big = new FakeCluster { Nodes = Enumerable.Range(1, 16).Select(i => new FakeCluster.N { Name = $"BN{i}", Disks = 26 }).ToList() };
big.Roles.AddRange(Enumerable.Range(1, 500).Select(i => new FakeCluster.R { Name = $"VM{i}", Owner = $"BN{i % 16 + 1}", Preferred = new() { $"BN{i % 16 + 1}", $"BN{(i + 1) % 16 + 1}" } }));
var cpu0 = Process.GetCurrentProcess().TotalProcessorTime;
var watch = Stopwatch.StartNew();
for (var i = 0; i < 20; i++)
    ClusterStepRules.Preconditions(RunSteps.Drain, big.Read().Snapshot!, "BN3", FakeCluster.S2dId, "BN3");
watch.Stop();
Console.WriteLine($"COST  16 nodes, 500 VMs, 416 disks: {watch.Elapsed.TotalMilliseconds / 20:0.00} ms per read+preconditions (fake read), {(Process.GetCurrentProcess().TotalProcessorTime - cpu0).TotalMilliseconds / 20:0.00} ms CPU");
Assert(logs.Any(l => l.Contains("check others_up")) && logs.Any(l => l.Contains("exit 0")) && logs.All(l => !l.Contains("password", StringComparison.OrdinalIgnoreCase)),
    "Cluster.log: checks, commands and exit codes, no secrets");

// === R3-2 (2026-12-19): no agent self-update on a cluster node while a run is active - or while that is not known ===
var h0 = new DateTime(2026, 12, 19, 9, 0, 0, DateTimeKind.Utc);
(bool, string) Hold(ClusterState? state, DateTime? at, bool? active, int steps = 0) => SelfUpdateHold.Decide(state, at, active, "run-9", steps, h0);
Assert(Hold(ClusterState.None, null, null).Item1, "R3-2: not a cluster node: updates as before (no answer needed)");
Assert(!Hold(ClusterState.Member, null, null).Item1 && Hold(ClusterState.Member, null, null).Item2.Contains("no answer from the Octofleet server since the agent started"),
    "R3-2: after the agent's own restart (no poll answer yet): held");
Assert(!Hold(ClusterState.Member, h0.AddMinutes(-11), false).Item1 && Hold(ClusterState.Member, h0.AddMinutes(-11), false).Item2.Contains("11 min old"),
    "R3-2: the server not reachable (last answer 11 min old): held, even though it said no run");
Assert(!Hold(ClusterState.Member, h0.AddSeconds(-30), true).Item1 && Hold(ClusterState.Member, h0.AddSeconds(-30), true).Item2.Contains("cluster run run-9 is active"),
    "R3-2: a run is active (any phase, a wait too): held");
Assert(!Hold(ClusterState.Member, h0.AddSeconds(-30), null).Item1, "R3-2: the server did not say (an older server, a read error): held");
Assert(Hold(ClusterState.Member, h0.AddMinutes(-9), false).Item1, "R3-2: a fresh answer (9 min) says no run: the update may go");
Assert(!Hold(ClusterState.Unknown, null, null).Item1 && !Hold(null, h0, true).Item1 && Hold(null, h0, false).Item1,
    "R3-2: membership unknown or not read: treated as a cluster node");
Assert(!Hold(ClusterState.None, h0, false, 1).Item1 && !Hold(ClusterState.Member, h0, false, 1).Item1,
    "R3-2: a cluster run's step or check running on this node holds it, whatever the server said");
SelfUpdateHold.Reset();
SelfUpdateHold.Answer(false, null, DateTime.UtcNow);
var hm = new ClusterMembership(ClusterState.Member, "S2DCLU", new[] { "S2N1", "S2N2" }, true, null);
Assert(SelfUpdateHold.Decide(hm, DateTime.UtcNow).Allowed, "R3-2: the poll's answer is kept: no run -> allowed");
var bgHold = new ClusterBackgroundStep();
var release = new TaskCompletionSource();
bgHold.TryStart("run-9", "S2N2", "wait_healthy", "i-9", DateTimeOffset.UtcNow, CancellationToken.None, async _ => await release.Task, out _);
Assert(!SelfUpdateHold.Decide(hm, DateTime.UtcNow).Allowed, "R3-2: a background wait (wait_healthy) holds the update while it runs");
release.SetResult();
bgHold.Current.Wait(5000);
SpinWait.SpinUntil(() => SelfUpdateHold.Decide(hm, DateTime.UtcNow).Allowed, 5000);
Assert(SelfUpdateHold.Decide(hm, DateTime.UtcNow).Allowed, "R3-2: ... and lets it go when the wait ended");
using (SelfUpdateHold.Step())
    Assert(!SelfUpdateHold.Decide(hm, DateTime.UtcNow).Allowed, "R3-2: a step job running here holds it");
SelfUpdateHold.Answer(true, "run-9", DateTime.UtcNow);
Assert(!SelfUpdateHold.Decide(hm, DateTime.UtcNow).Allowed, "R3-2: the next poll says a run is active: held");
SelfUpdateHold.Reset();
// the wiring: the poll records the answer; every update path asks right before it installs
var updater = File.ReadAllText(Path.Combine(repo, "src/OctofleetAgent.Service/AutoUpdater.cs"));
var pollerSource = File.ReadAllText(Path.Combine(repo, "src/OctofleetAgent.Service/JobPoller.cs"));
Assert(updater.IndexOf("HoldAllows(\"before installing\")", StringComparison.Ordinal) is var i1 && i1 > 0
    && i1 < updater.IndexOf("await DownloadAndInstall(release.Version", StringComparison.Ordinal)
    && updater.IndexOf("HoldAllows(\"before installing\")", i1 + 1, StringComparison.Ordinal) is var i2 && i2 > 0
    && i2 < updater.IndexOf("var msiexec = Process.Start", StringComparison.Ordinal)
    && updater.IndexOf("HoldAllows(\"before the update script\")", StringComparison.Ordinal) is var i3 && i3 > 0
    && i3 < updater.IndexOf("FileName = \"powershell.exe\"", StringComparison.Ordinal)
    && System.Text.RegularExpressions.Regex.Matches(updater, "HoldAllows\\(\"before the check\"\\)").Count == 2,
    "R3-2: AutoUpdater asks the hold before each check and right before msiexec, the zip install and its update script");
Assert(pollerSource.Contains("Cluster.SelfUpdateHold.Answer(result?.ClusterRun?.Active, result?.ClusterRun?.RunId, DateTime.UtcNow);")
    && System.Text.RegularExpressions.Regex.Matches(pollerSource, @"using var hold = Cluster\.SelfUpdateHold\.Step\(\);").Count == 2,
    "R3-2: the job poll records the server's answer; a check and a step hold the update while they run");

// C7-1: the E2E spec's confirmed run in German (154) answers with what this agent makes, never by hand: node S2N2 of
// the 3-node S2D cluster through its whole turn on one cluster that changes as the steps run - each fresh check before
// a step (the planner from that step) and each step's result (the executor) - then S2N3's check before its drain. The
// committed file must be what the agent makes now (CRUN_WRITE_E2E=1 writes it); only times read from the clock are fixed.
var e2eCluster = FakeCluster.ThreeNodeS2d();
var e2eOptions = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase, WriteIndented = true,
    DefaultIgnoreCondition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull,
    Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping };
var e2eChecks = new System.Text.Json.Nodes.JsonObject { ["S2N2"] = new System.Text.Json.Nodes.JsonObject(), ["S2N3"] = new System.Text.Json.Nodes.JsonObject() };
var e2eSteps = new System.Text.Json.Nodes.JsonObject();
List<DrainedRole>? e2eDrained = null;
System.Text.Json.Nodes.JsonObject E2eFixed(System.Text.Json.Nodes.JsonObject o)
{
    foreach (var key in new[] { "readAt", "bootedAt" })
        if (o.ContainsKey(key)) o[key] = "2026-12-17T09:05:00.000Z";
    foreach (var key in new[] { "readMs", "planMs", "cpuMs", "durationMs" })
        if (o.ContainsKey(key)) o[key] = 300;
    o.Remove("queryCpuMs");
    if (o["log"] is System.Text.Json.Nodes.JsonArray log)
        o["log"] = new System.Text.Json.Nodes.JsonArray(log.Select(l => (System.Text.Json.Nodes.JsonNode?)System.Text.Json.Nodes.JsonValue.Create(
            System.Text.RegularExpressions.Regex.Replace(System.Text.RegularExpressions.Regex.Replace(l!.GetValue<string>(), @"^\d{4}-\d\d-\d\dT[\d:.]+Z ", "2026-12-17T09:05:00.000Z "),
                @"\b(planned|done) in \d+ ms\b", "$1 in 1 ms"))).ToArray());   // the measured times of the planner and the step
    foreach (var side in new[] { "before", "after" })
        if (o[side] is System.Text.Json.Nodes.JsonObject state && state.ContainsKey("readAt"))
            state["readAt"] = "2026-12-17T09:05:00.000Z";
    return o;
}
void E2eCheck(string node, string from, bool pending, int position)
{
    e2eCluster.Local = node;
    var read = e2eCluster.Read();
    var payload = JsonSerializer.Serialize(new { runId = "RUN", mode = "pretend", node, clusterId = FakeCluster.S2dId, position, count = 3, last = false, from,
        updates = Array.Empty<string>(), drained = from == RunSteps.Failback ? e2eDrained!.Select(r => new { name = r.Name, type = r.Type, core = r.Core, state = r.State }) : null });
    var report = ClusterPretendExecutor.Run(payload, new FixedReader(read with { Snapshot = read.Snapshot! with { Local = Calm(pending) } }), (_, _) => { }, "0.12.3.0");
    var step = report.Steps.Single(st => st.Step == from);
    Assert(report.StopStep == null && step.Decision == (from == RunSteps.Install || (from == RunSteps.MaintenanceOff && Calm(pending).BuildNumber >= ClusterStepRules.WindowsEndsMaintenanceFromBuild) ? RunDecisions.Skip : RunDecisions.WouldDo),   // C9-10: 2022+ skips maintenance off
        $"C7-1 E2E: {node}'s check before {from} lets the run go on ({step.Decision}: {step.Reason})");
    e2eChecks[node]![from] = E2eFixed(JsonSerializer.SerializeToNode(report, e2eOptions)!.AsObject());
}
void E2eStep(StepResult r)
{
    Assert(r.Result == StepResults.Done, $"C7-1 E2E: {r.Step} done ({r.Reason})");
    e2eSteps[r.Step] = E2eFixed(JsonSerializer.SerializeToNode(r, e2eOptions)!.AsObject());
}
restartAnswer = null;
E2eCheck("S2N2", RunSteps.Drain, true, 1);
var e2eDrain = RunStep(e2eCluster, "S2N2", RunSteps.Drain);
e2eDrained = e2eDrain.Drained;
E2eStep(e2eDrain);
E2eCheck("S2N2", RunSteps.MaintenanceOn, true, 1);
E2eStep(RunStep(e2eCluster, "S2N2", RunSteps.MaintenanceOn));
E2eCheck("S2N2", RunSteps.Install, true, 1);
E2eCheck("S2N2", RunSteps.Restart, true, 1);
E2eStep(RunStep(e2eCluster, "S2N2", RunSteps.Restart));
E2eCheck("S2N2", RunSteps.MaintenanceOff, false, 1);
E2eStep(RunStep(e2eCluster, "S2N2", RunSteps.MaintenanceOff));
E2eCheck("S2N2", RunSteps.Resume, false, 1);
E2eStep(RunStep(e2eCluster, "S2N2", RunSteps.Resume));
E2eStep(RunStep(e2eCluster, "S2N2", RunSteps.WaitHealthy));
var e2eUpdates = new FakeUpdates { State = State("20348.2849", false, Array.Empty<string>(), Array.Empty<string>()) };
e2eCluster.Local = "S2N2";
E2eStep(Seen(new ClusterStepExecutor(e2eCluster, e2eCluster, _ => null, (p, _) => clock += p, () => clock, (l, line) => logs.Add($"[{l}] {line}")) { Updates = e2eUpdates }
    .Run(JsonSerializer.Serialize(new { runId = "run-7", node = "S2N2", clusterId = FakeCluster.S2dId, step = RunSteps.UpdateCheck, attempt = 1, timeoutSeconds = 1800,
        pollSeconds = 15, mode = "confirm", updateCheck = new { buildBefore = "20348.2849", installed = Array.Empty<string>(), approved = Array.Empty<string>(),
            cumulative = Array.Empty<string>(), scanSeconds = 1740, restartOnly = true } }), "0.12.3.0", CancellationToken.None)));
E2eCheck("S2N2", RunSteps.Failback, false, 1);
E2eStep(RunStep(e2eCluster, "S2N2", RunSteps.Failback, roles: e2eDrained));
E2eCheck("S2N3", RunSteps.Drain, true, 2);
var e2eStepPath = Path.Combine(repo, "tests/e2e/specs/fixtures/cluster-step-texts.json");
var e2eStepJson = new System.Text.Json.Nodes.JsonObject { ["checks"] = e2eChecks, ["steps"] = e2eSteps }.ToJsonString(e2eOptions).Replace("\r\n", "\n") + "\n";
if (Environment.GetEnvironmentVariable("CRUN_WRITE_E2E") == "1")
    File.WriteAllText(e2eStepPath, e2eStepJson);
Assert(File.Exists(e2eStepPath) && File.ReadAllText(e2eStepPath) == e2eStepJson,
    "C7-1: tests/e2e/specs/fixtures/cluster-step-texts.json is what the agent makes now (rerun with CRUN_WRITE_E2E=1)");

// === C8-13 (lab 2026-12-19): Windows Server 2019+ puts a drained node's disks into storage maintenance by itself ===
// Tonight's state, read 1 s after the drain of node 3 (invented names): node 3 Paused / drain Completed, its 4 disks still
// OK (0 of 4 in maintenance), 1 of 2 virtual disks Warning/Degraded, the repair job Suspended, the pool Healthy; a few
// seconds later Failover Cluster Manager showed its 4 disks In Maintenance (Warning).
ClusterSnapshot Lab(int ownIn = 0, int ownEntering = 0, Action<List<StorageNodeDisks>>? disks = null, List<VirtualDiskItem>? vds = null,
    List<StoragePoolItem>? pools = null, List<StorageJobItem>? jobs = null, bool poolsRead = true, ClusterRoleItem? sddc = null)
{
    PhysicalDiskItem D(string n, int i, int health, int code) => new($"{n}-Disk{i}", $"SN-{n}-{i}", health, health switch { 0 => "Healthy", 1 => "Warning", _ => "Unhealthy" },
        new() { code switch { 2 => "OK", 0xD01C => "Starting Maintenance Mode", 0xD016 => "In Maintenance Mode", 13 => "Lost Communication", _ => code.ToString(System.Globalization.CultureInfo.InvariantCulture) } },
        "Auto-Select", "SSD", code is 0xD01C or 0xD016 or 0xD01D, StatusCodes: new() { code }, InMaintenance: code == 0xD016);
    StorageNodeDisks G(string n, List<PhysicalDiskItem> list) => new(n, list.Count, list.Count(d => d.Health == 0), list.Count(d => d.Health == 1),
        list.Count(d => d.Health == 2), 0, list.Count(d => d.Maintenance), list, list.Count(d => d.InMaintenance));
    var own = Enumerable.Range(1, 4).Select(i => i <= ownIn ? D("LABN3", i, 1, 0xD016) : i <= ownIn + ownEntering ? D("LABN3", i, 1, 0xD01C) : D("LABN3", i, 0, 2)).ToList();
    var groups = new List<StorageNodeDisks>
    {
        G("LABN1", Enumerable.Range(1, 4).Select(i => D("LABN1", i, 0, 2)).ToList()),
        G("LABN2", Enumerable.Range(1, 4).Select(i => D("LABN2", i, 0, 2)).ToList()),
        G("LABN3", own),
    };
    disks?.Invoke(groups);
    var states = new Dictionary<int, string> { [0] = "Up", [2] = "Paused" };
    return new ClusterSnapshot(FakeCluster.S2dId, "LABCLU", true,
        SnapshotPart<ClusterNodeItem>.Of(new ClusterNodeItem("LABN1", null, 0, "Up", 0, "Not initiated", null), new ClusterNodeItem("LABN2", null, 0, "Up", 0, "Not initiated", null),
            new ClusterNodeItem("LABN3", null, 2, "Paused", 2, "Completed", null)),
        SnapshotPart<ClusterRoleItem>.Of(
            new ClusterRoleItem("Cluster Group", null, 1, "Cluster", true, 0, "Online", "LABN1", null, true, null, null, 2000, new(), new()),
            new ClusterRoleItem("Available Storage", null, 2, "Available Storage", true, 1, "Offline", "LABN2", null, true, null, null, 2000, new(), new()),
            sddc ?? new ClusterRoleItem("SDDC Group", null, 123, "Core SDDC", true, 0, "Online", "LABN1", null, true, null, null, 2000, new(),
                FakeCluster.SddcGroup("LABN1").Resources!),
            new ClusterRoleItem("lab-vm-03", null, 111, "Virtual machine", false, 0, "Online", "LABN1", null, true, null, null, 2000, new(), new())),
        SnapshotPart<VirtualDiskItem>.Of((vds ?? new()
        {
            new VirtualDiskItem("ClusterPerformanceHistory", 0, "Healthy", new() { "OK" }, "Mirror", null, null, new() { 2 }),
            new VirtualDiskItem("LabVol1", 1, "Warning", new() { "Degraded" }, "Mirror", null, null, new() { 3 }),
        }).ToArray()),
        poolsRead ? SnapshotPart<StoragePoolItem>.Of((pools ?? new() { new StoragePoolItem("Lab S2D", 0, "Healthy", new() { "OK" }, false, null, null) }).ToArray())
            : SnapshotPart<StoragePoolItem>.Failed("timed out"),
        SnapshotPart<StorageNodeDisks>.Of(groups.ToArray()),
        SnapshotPart<StorageJobItem>.Of((jobs ?? new() { new StorageJobItem("LabVol1-Repair", 5, "Suspended", false, 0, null, null) }).ToArray()),
        null, SnapshotPart<HealthFaultItem>.Of());
}
List<RunCheck> LabPre(ClusterSnapshot snap, string step = RunSteps.MaintenanceOn) => ClusterStepRules.Preconditions(step, snap, "LABN3", FakeCluster.S2dId, "LABN3");
string LabFailed(List<RunCheck> checks) => string.Join(", ", checks.Where(c => c.Ok == false).Select(c => c.Id));
var labNow = LabPre(Lab());
Assert(LabFailed(labNow) == "" && labNow.Any(c => c.Id == "after_drain_virtual_disks" && c.Ok == true) && labNow.All(c => c.Id != "virtual_disks"),
    $"C8-13: tonight's state 1 s after the drain (0 of 4 in maintenance, 1 of 2 virtual disks Degraded, repair Suspended): maintenance_on goes on ({LabFailed(labNow)})");
var labFcm = Lab(ownIn: 4);
Assert(LabFailed(LabPre(labFcm)) == "" && ClusterStepRules.AlreadyThere(RunSteps.MaintenanceOn, labFcm, "LABN3")?.En
        == "all 4 disks of LABN3 are In Maintenance Mode already (Windows does it when a node is paused): nothing to run",
    "C8-13: tonight's state seconds later (4 of 4 In Maintenance, Warning): maintenance_on goes on, nothing to run (Windows did it)");
var labMoving = Lab(ownEntering: 4);
Assert(LabFailed(LabPre(labMoving)) == "" && ClusterStepRules.WindowsMoving(RunSteps.MaintenanceOn, labMoving, "LABN3")
        && ClusterStepRules.AlreadyThere(RunSteps.MaintenanceOn, labMoving, "LABN3") == null,
    "C8-13: Windows on its way (4 disks Starting Maintenance Mode): goes on, the command is not raced, the end state is waited for");
Assert(LabFailed(LabPre(Lab(ownIn: 4), RunSteps.Restart)) == "", "C8-13: the restart's checks pass on tonight's state with all 4 disks In Maintenance");

// === C9-4 (the lab rerun, 2026-12-20 09:49): the state after the drain of the second node as the raw CIM read gave it ===
// node 2's 4 disks HealthStatus 1 / OperationalStatus [53270], every other disk 0 / [2]; both virtual disks (LabVol1 and
// ClusterPerformanceHistory) 1 / [3]; both repairs JobState 5; the pool 0 / OK. Round 8's agent took 53270 for "not in
// maintenance" (it had 0xD012) and stopped the run: "Msft Virtual Disk Warning/In Maintenance Mode x4".
ClusterSnapshot Rerun0949() => Lab(
    disks: g => g[2] = g[2] with
    {
        Healthy = 0, Warning = 4, Maintenance = 4, InMaintenanceCount = 4,
        Disks = g[2].Disks.Select(d => d with { Health = 1, HealthName = "Warning", OperationalStatus = new() { "In Maintenance Mode" },
            StatusCodes = new() { 53270 }, Maintenance = true, InMaintenance = true }).ToList(),
    },
    vds: new()
    {
        new VirtualDiskItem("ClusterPerformanceHistory", 1, "Warning", new() { "Degraded" }, "Mirror", null, null, new() { 3 }),
        new VirtualDiskItem("LabVol1", 1, "Warning", new() { "Degraded" }, "Mirror", null, null, new() { 3 }),
    },
    jobs: new()
    {
        new StorageJobItem("LabVol1-Repair", 5, "Suspended", false, 0, 0, 3221225472),
        new StorageJobItem("ClusterPerformanceHistory-Repair", 5, "Suspended", false, 0, 0, 4294967296),
    });
var rerun = Rerun0949();
Assert(LabFailed(LabPre(rerun)) == "" && ClusterStepRules.AlreadyThere(RunSteps.MaintenanceOn, rerun, "LABN3")?.En
        == "all 4 disks of LABN3 are In Maintenance Mode already (Windows does it when a node is paused): nothing to run",
    $"C9-4: the 09:49 lab state (4 disks [53270], virtual disks [3], repairs Suspended): maintenance_on goes on, nothing to run ({LabFailed(LabPre(rerun))})");
Assert(LabFailed(LabPre(rerun, RunSteps.Restart)) == "", "C9-4: the restart's checks pass on the 09:49 lab state");
// the same disks with round 8's constants (0xD012 is MSFT_Disk's "No Media", no physical disk status): not maintenance - stop
var round8 = Lab(disks: g => g[2] = g[2] with
{
    Healthy = 0, Warning = 4,
    Disks = g[2].Disks.Select(d => d with { Health = 1, HealthName = "Warning", StatusCodes = new() { 0xD012 } }).ToList(),
});
Assert(LabFailed(LabPre(round8)).Contains("after_drain_own_disks"), "C9-4: a code that is no maintenance code (0xD012) is a second cause: stop");

// === C8-8: the S2D Health Service (lab 2026-12-19: 'Health' Failed, SDDC Group Pending after a full cluster start) ===
ClusterRoleItem Sddc(int groupState = 0, int health = 2, int perf = 2, bool resources = true) =>
    new("SDDC Group", null, 123, "Core SDDC", true, groupState, ClusterInventory.GroupStates[groupState], "LABN1", null, true, null, null, 2000, new(),
        resources ? new()
        {
            new ClusterResourceItem("Cluster Virtual Disk (ClusterPerformanceHistory)", "Physical Disk", perf, ClusterInventory.ResourceStates[perf]),
            new ClusterResourceItem("Health", "Health Service", health, ClusterInventory.ResourceStates[health]),
            new ClusterResourceItem("SDDC Management", "SDDC Management", 2, "Online"),
        } : null);
Assert(LabPre(Lab()).Single(c => c.Id == "health_service") is { Ok: true } hs
       && hs.Value == "SDDC Group Online: Cluster Virtual Disk (ClusterPerformanceHistory) Online, Health Online, SDDC Management Online",
    "C8-8: the Health Service, its group and the performance history disk Online: the check passes and names them");
foreach (var (what, sddc) in new (string, ClusterRoleItem?)[]
{
    ("the Health resource Failed", Sddc(health: 4)),
    ("the SDDC Group Pending", Sddc(groupState: 4)),
    ("the SDDC Group Failed", Sddc(groupState: 2)),
    ("the performance history disk Failed", Sddc(perf: 4)),
    ("the performance history disk Online Pending", Sddc(perf: 129)),
    ("the group's resources not read", Sddc(resources: false)),
    ("no SDDC Group (an S2D cluster always has one)", new ClusterRoleItem("Other", null, 107, "Generic application", false, 0, "Online", "LABN1", null, true, null, null, 2000, new(), new())),
})
{
    foreach (var step in new[] { RunSteps.Drain, RunSteps.MaintenanceOn, RunSteps.Restart, RunSteps.Failback, RunSteps.Rebalance })
    {
        var snap = step == RunSteps.Drain || step == RunSteps.Failback || step == RunSteps.Rebalance
            ? Lab(sddc: sddc) with { Nodes = SnapshotPart<ClusterNodeItem>.Of(new ClusterNodeItem("LABN1", null, 0, "Up", 0, "Not initiated", null),
                new ClusterNodeItem("LABN2", null, 0, "Up", 0, "Not initiated", null), new ClusterNodeItem("LABN3", null, 0, "Up", 0, "Not initiated", null)) }
            : Lab(sddc: sddc);
        var hc = LabPre(snap, step).SingleOrDefault(c => c.Id == "health_service");
        Assert(hc is { Ok: false }, $"C8-8: {what}: the check before {step} stops the run ({hc?.Value})");
    }
    Assert(!ClusterStepRules.Done(RunSteps.WaitHealthy, Lab(ownIn: 0, sddc: sddc) with
        {
            Nodes = SnapshotPart<ClusterNodeItem>.Of(new ClusterNodeItem("LABN1", null, 0, "Up", 0, "Not initiated", null),
                new ClusterNodeItem("LABN2", null, 0, "Up", 0, "Not initiated", null), new ClusterNodeItem("LABN3", null, 0, "Up", 0, "Not initiated", null)),
            VirtualDisks = SnapshotPart<VirtualDiskItem>.Of(new VirtualDiskItem("LabVol1", 0, "Healthy", new() { "OK" }, "Mirror", null, null, new() { 2 })),
            Jobs = SnapshotPart<StorageJobItem>.Of(),
        }, "LABN3").Done, $"C8-8: {what}: the cluster is not healthy (wait_healthy waits)");
}
var healthyAfter = Lab(ownIn: 0) with
{
    Nodes = SnapshotPart<ClusterNodeItem>.Of(new ClusterNodeItem("LABN1", null, 0, "Up", 0, "Not initiated", null),
        new ClusterNodeItem("LABN2", null, 0, "Up", 0, "Not initiated", null), new ClusterNodeItem("LABN3", null, 0, "Up", 0, "Not initiated", null)),
    VirtualDisks = SnapshotPart<VirtualDiskItem>.Of(new VirtualDiskItem("LabVol1", 0, "Healthy", new() { "OK" }, "Mirror", null, null, new() { 2 })),
    Jobs = SnapshotPart<StorageJobItem>.Of(),
};
Assert(ClusterStepRules.Done(RunSteps.WaitHealthy, healthyAfter, "LABN3").Done, "C8-8: with the Health Service Online the cluster is healthy");
Assert(!ClusterStepRules.Done(RunSteps.WaitHealthy, healthyAfter with { Roles = SnapshotPart<ClusterRoleItem>.Failed("timed out") }, "LABN3").Done,
    "C8-8: roles not read: not healthy (the Health Service unknown)");

// a second cause: stop
foreach (var (what, snap, id) in new (string, ClusterSnapshot, string)[]
{
    ("a disk of another node in maintenance", Lab(disks: g => g[0] = g[0] with { Maintenance = 1, InMaintenanceCount = 1,
        Disks = g[0].Disks.Select((d, i) => i == 0 ? d with { StatusCodes = new() { 0xD016 }, Maintenance = true, InMaintenance = true, Health = 1 } : d).ToList(), Healthy = 3, Warning = 1 }), "after_drain_other_disks"),
    ("a disk of another node Lost Communication", Lab(disks: g => g[1] = g[1] with { Disks = g[1].Disks.Select((d, i) => i == 2 ? d with { StatusCodes = new() { 13 }, OperationalStatus = new() { "Lost Communication" } } : d).ToList() }), "after_drain_other_disks"),
    ("a disk of another node Unhealthy", Lab(disks: g => g[1] = g[1] with { Healthy = 3, Unhealthy = 1, Disks = g[1].Disks.Select((d, i) => i == 2 ? d with { Health = 2, HealthName = "Unhealthy" } : d).ToList() }), "after_drain_other_disks"),
    ("another node's disks missing", Lab(disks: g => g.RemoveAt(0)), "after_drain_other_disks"),
    ("a disk of the node itself Lost Communication", Lab(disks: g => g[2] = g[2] with { Disks = g[2].Disks.Select((d, i) => i == 0 ? d with { StatusCodes = new() { 13 } } : d).ToList() }), "after_drain_own_disks"),
    ("a virtual disk Incomplete", Lab(vds: new() { new VirtualDiskItem("LabVol1", 1, "Warning", new() { "Incomplete" }, "Mirror", null, null, new() { 0xD003 }) }), "after_drain_virtual_disks"),
    ("a virtual disk Unhealthy", Lab(vds: new() { new VirtualDiskItem("LabVol1", 2, "Unhealthy", new() { "Degraded" }, "Mirror", null, null, new() { 3 }) }), "after_drain_virtual_disks"),
    ("a virtual disk Detached", Lab(vds: new() { new VirtualDiskItem("LabVol1", 1, "Warning", new() { "Detached" }, "Mirror", null, null, new() { 0xD002 }) }), "after_drain_virtual_disks"),
    ("a virtual disk without codes and not OK", Lab(vds: new() { new VirtualDiskItem("LabVol1", 1, "Warning", new() { "Degraded" }, "Mirror", null, null, null) }), "after_drain_virtual_disks"),
    ("the pool Unhealthy", Lab(pools: new() { new StoragePoolItem("Lab S2D", 2, "Unhealthy", new() { "Degraded" }, false, null, null) }), "after_drain_pool"),
    ("the pool read-only", Lab(pools: new() { new StoragePoolItem("Lab S2D", 1, "Warning", new() { "Degraded" }, true, null, null) }), "after_drain_pool"),
    ("the pool not read", Lab(poolsRead: false), "parts_read"),
    ("a repair Running right after the drain", Lab(jobs: new() { new StorageJobItem("LabVol1-Repair", 4, "Running", true, 10, null, null) }), "after_drain_storage_jobs"),
    ("a storage job Exception", Lab(jobs: new() { new StorageJobItem("LabVol1-Repair", 10, "Exception", false, 10, null, null) }), "after_drain_storage_jobs"),
})
{
    var checks = LabPre(snap);
    Assert(checks.FirstOrDefault(c => c.Ok == false)?.Id == id, $"C8-13: {what} after the drain: maintenance_on refused at {id} ({LabFailed(checks)})");
    if (id != "after_drain_own_disks")
        Assert(LabPre(snap with { Disks = SnapshotPart<StorageNodeDisks>.Of(snap.Disks!.Items!.Select(g => g.Name == "LABN3"
            ? g with { Maintenance = 4, InMaintenanceCount = 4, Disks = g.Disks.Select(d => d with { StatusCodes = new() { 0xD016 }, Maintenance = true, InMaintenance = true, Health = 1 }).ToList() }
            : g).ToArray()) }, RunSteps.Restart).Any(c => c.Ok == false), $"C8-13: {what}: the restart is refused too");
}
// the same snapshot decides the same in the fresh pretend before the click and in the agent's step (parity)
foreach (var snap in new[] { Lab(), Lab(jobs: new() { new StorageJobItem("LabVol1-Repair", 4, "Running", true, 10, null, null) }) })
{
    var freshLab = ClusterRunPlanner.Evaluate(snap, new PretendRequest("run-8", "LABN3", FakeCluster.S2dId, 1, 3, false, 120, 60, RunSteps.MaintenanceOn), "LABN3");
    var labClock = clock;
    var agent = Seen(new ClusterStepExecutor(new FixedReader(new ClusterReadResult(snap, "LABN3", null, 1, 1)), new FakeCluster(), _ => null,
            (pause, _) => labClock += pause, () => labClock, (_, _) => { })
        .Run(Payload("LABN3", RunSteps.MaintenanceOn, timeout: 120), "0.12.3.0", CancellationToken.None));
    Assert((freshLab.StopStep == RunSteps.MaintenanceOn) == (agent.Result == StepResults.Refused) && freshLab.Steps[0].Checks.All(c => c.Id != ClusterRunPlanner.ExpectedAfterDrain),
        $"C8-13: pretend before the click and the agent decide alike ({freshLab.StopStep ?? "goes on"} / {agent.Result})");
}

// the whole node turn on a Windows Server 2019+ fake: the drain puts the disks into maintenance by itself
foreach (var (reads, failsWhileMoving) in new[] { (4, false), (4, true), (2, false) })
{
    var win = FakeCluster.ThreeNodeS2d();
    win.PauseMaintenance = true;
    win.MaintenanceReads = reads;
    win.EnableFailsWhileMoving = failsWhileMoving;
    win.JobsFinishAfterReads = 3;
    var label = $"C8-13 (Windows 2019+, disks in maintenance after {reads} reads{(failsWhileMoving ? ", Enable fails while Windows moves them" : "")})";
    var wd = RunStep(win, "S2N2", RunSteps.Drain);
    var wm = RunStep(win, "S2N2", RunSteps.MaintenanceOn);
    var enableRuns = win.Commands.Count(c => c.Contains("Enable-StorageMaintenanceMode"));
    Assert(wd.Result == StepResults.Done && wm.Result == StepResults.Done && (wm.DoneValue!.Contains("6 of 6") || wm.Reason.StartsWith("all 6 disks of S2N2 are In Maintenance Mode already")),
        $"{label}: maintenance_on done ({wm.Result}: {wm.Reason})");
    Assert(reads == 2 ? enableRuns == 0 && wm.Command == null : enableRuns == 1,
        $"{label}: Enable-StorageMaintenanceMode run {enableRuns} time(s) - only when Windows had not done it");
    if (failsWhileMoving)
        Assert(logs.Any(l => l.Contains("the command failed (exit 1), but Windows is moving the disks of S2N2 the same way by itself")),
            $"{label}: a failed Enable while Windows moves the disks: the end state decides, logged");
    var wr = RunStep(win, "S2N2", RunSteps.Restart);
    var wo = RunStep(win, "S2N2", RunSteps.MaintenanceOff);
    var wu = RunStep(win, "S2N2", RunSteps.Resume);
    var wh = RunStep(win, "S2N2", RunSteps.WaitHealthy, healthWait: noMin);
    var wf = RunStep(win, "S2N2", RunSteps.Failback, roles: wd.Drained);
    Assert(new[] { wr, wo, wu, wh, wf }.All(x => x.Result == StepResults.Done), $"{label}: restart, maintenance off, resume, wait, failback all done " +
        string.Join(", ", new[] { wr, wo, wu, wh, wf }.Select(x => $"{x.Step} {x.Result} {x.Reason}")));
}
// C9-10 (lab 2026-12-20, learn.microsoft.com maintain-servers): Windows Server 2022+ (build >= 20348) ends the storage
// maintenance on the resume - maintenance off has nothing to run, the resume does not need the disks out first, wait_healthy
// sees them out; 2019 (17763) keeps the documented order (Disable before the resume). Build numbers: Microsoft's release info.
foreach (var (build, endsOnResume) in new[] { (26100, true), (20348, true), (17763, false) })
{
    var c910 = FakeCluster.ThreeNodeS2d();
    c910.PauseMaintenance = true;
    c910.MaintenanceEndsOnResume = endsOnResume;
    c910.LocalReport = new NodeLocalReport { BuildNumber = build, Build = $"{build}.1" };
    c910.JobsFinishAfterReads = 3;
    var label = $"C9-10 build {build}";
    var d = RunStep(c910, "S2N2", RunSteps.Drain);
    var m = RunStep(c910, "S2N2", RunSteps.MaintenanceOn);
    var r = RunStep(c910, "S2N2", RunSteps.Restart);
    var off = RunStep(c910, "S2N2", RunSteps.MaintenanceOff);
    var res = RunStep(c910, "S2N2", RunSteps.Resume);
    var wh = RunStep(c910, "S2N2", RunSteps.WaitHealthy, healthWait: noMin);
    Assert(new[] { d, m, r, res, wh }.All(x => x.Result == StepResults.Done),
        $"{label}: drain, maintenance on, restart, resume, wait done " + string.Join(", ", new[] { d, m, r, off, res, wh }.Select(x => $"{x.Step} {x.Result} {x.Reason}")));
    var disables = c910.Commands.Count(c => c.Contains("Disable-StorageMaintenanceMode"));
    if (endsOnResume)
        Assert(off.Result == StepResults.Skipped && off.Command == null && disables == 0
            && off.Reason == $"Windows takes the disks of S2N2 out of maintenance on the resume (Windows Server 2022 and later, build {build}): nothing to run"
            && c910.Node("S2N2").Maintenance == 0,
            $"{label}: maintenance off skipped (Windows ends it on the resume), no Disable run, disks out after the resume ({off.Result}: {off.Reason})");
    else
        Assert(off.Result == StepResults.Done && disables == 1, $"{label}: maintenance off runs Disable before the resume ({off.Result}: {off.Reason})");
    var planned = ClusterRunPlanner.MaintenanceOff(c910.Read().Snapshot!, "S2N2");
    Assert(endsOnResume ? planned.Decision == RunDecisions.Skip && planned.Command == null : planned.Decision == RunDecisions.WouldDo,
        $"{label}: the plan says the same ({planned.Decision})");
}
Assert(ClusterStepRules.WindowsEndsMaintenanceFromBuild == 20348, "C9-10: from Windows Server 2022 (OS build 20348, Microsoft's release info)");
// idempotent: maintenance off with no disk in maintenance any more - nothing to run; a node Up at resume - refused
var idem = FakeCluster.ThreeNodeS2d();
idem.Node("S2N2").State = 2;
var idemOff = RunStep(idem, "S2N2", RunSteps.MaintenanceOff);
Assert(idemOff.Result == StepResults.Done && idemOff.Command == null && idem.Commands.Count == 0 && idemOff.Reason == "no disk of S2N2 is in maintenance any more: nothing to run",
    "C8-13: maintenance off when Windows left maintenance already: done, nothing run");
idem.Node("S2N2").State = 0;
var idemResume = RunStep(idem, "S2N2", RunSteps.Resume);
Assert(idemResume.Result == StepResults.Refused && idem.Commands.Count == 0,
    "C8-13: resume of a node that is Up already: refused (Windows never resumes by itself - someone else did), nothing run");
// wait_healthy: a repair Suspended while the node's disks are in maintenance, then running - waited for, never a failure
var susp = FakeCluster.ThreeNodeS2d();
susp.StartRepair(8);
susp.JobState = 5;
susp.Node("S2N2").Maintenance = 6;
susp.OnRead = (n, c) => { if (n == 3) c.Node("S2N2").Maintenance = 0; if (n == 5) c.JobState = 4; };
var suspResult = Wait(susp, noMin);
Assert(suspResult.Result == StepResults.Done && suspResult.Reads!.Any(l => l.Contains("Repair0 Suspended")),
    $"C8-13: a repair Suspended (disks in maintenance, then for 2 reads after) then running: waited for, done ({suspResult.Result}: {suspResult.Reason})");
var suspStuck = FakeCluster.ThreeNodeS2d();
suspStuck.StartRepair(1000);
suspStuck.JobState = 5;
var suspStuckResult = Wait(suspStuck, noMin);
Assert(suspStuckResult.Result == StepResults.Failed && suspStuckResult.Reason.StartsWith("the storage repair does not go on: job Repair0 is still Suspended 5 min after no disk is in maintenance any more")
    && suspStuckResult.Reads!.Count == 11, $"C8-13: a repair still Suspended 5 min after maintenance ended: stops ({suspStuckResult.Reads!.Count} reads, {suspStuckResult.Reason})");

// C7-1: every text of every step result is coded and renders back to exactly its English (the run page shows it in the
// reader's language only then); a text left uncoded is a name, a value or a command - no English words
var englishWord = new System.Text.RegularExpressions.Regex(@"\b(would|the|and|not|every|before|after|with|from|until|which|this|that|its|their|none|been|has|have|were|nothing|only|other|others|should|could|when|where|while|without|because|than|then|these|those|into|about|already|still|of|to|is|are|be|by|for|or|at|it|as|if|on|no|yes|read|moves?|checks?|nodes?|roles?|runs?|stops?|waits?)\b");
var stepTextErrors = new List<string>();
var stepTexts = 0;
void StepText(string where, string? en, System.Text.Json.Nodes.JsonNode? node, bool mustBeCoded)
{
    if (string.IsNullOrEmpty(en))
        return;
    if (node == null)
    {
        var words = System.Text.RegularExpressions.Regex.Replace(en, @"\b(MSCluster|MSFT|Msvm|Win32)_[A-Za-z_.]+|\bS2D on \w+", "");
        if (mustBeCoded || englishWord.IsMatch(words))
            stepTextErrors.Add($"{where} not coded: {en}");
        return;
    }
    stepTexts++;
    try
    {
        var got = RenderStepText(node, stepTemplates);
        if (got != en)
            stepTextErrors.Add($"{where}: \"{got}\" != \"{en}\"");
    }
    catch (Exception ex) { stepTextErrors.Add($"{where}: {ex.Message}"); }
}
foreach (var r in seenResults)
{
    var where = $"{r.Step} {r.Result}";
    StepText($"{where} reason", r.Reason, r.T?["reason"], false);   // "Up": a value read from Windows
    StepText($"{where} doneValue", r.DoneValue, r.T?["doneValue"], false);
    for (var i = 0; i < (r.Reads?.Count ?? 0); i++)
        StepText($"{where} reads[{i}]", r.Reads![i], r.T?["reads"]?[i], true);
    for (var i = 0; i < (r.UpdateValues?.Count ?? 0); i++)
        StepText($"{where} updateValues[{i}]", r.UpdateValues![i], r.T?["updateValues"]?[i], true);
    foreach (var (side, state) in new[] { ("before", r.Before), ("after", r.After) })
        if (state != null)
            foreach (var (field, en) in new[] { ("nodes", state.Nodes), ("rolesOnTarget", state.RolesOnTarget), ("targetDisks", state.TargetDisks), ("storage", state.Storage) })
                StepText($"{where} {side}.{field}", en, state.T?[field], false);
    foreach (var c in r.Checks)
        foreach (var field in new[] { "label", "reads", "value", "expected" })
        {
            var tx = c.Text(field);
            StepText($"{where} check {c.Id}.{field}", tx.En, tx.Node, field == "label");
        }
}
Assert(seenResults.Count > 40 && stepTexts > 500 && stepTextErrors.Count == 0,
    $"C7-1: every text of {seenResults.Count} step results is coded and renders back ({stepTexts} texts): {string.Join("; ", stepTextErrors.Distinct().Take(8))}");
Assert(stepTemplateConflicts.Count == 0, $"C7-1: a code has one template ({string.Join(", ", stepTemplateConflicts.Distinct())})");

// C8-18: the cluster logs collection (ClusterLogTests.cs)
OctofleetAgent.ClusterSteps.Tests.ClusterLogTests.Run(Assert, repo);
// the events a run asks a node for, and what a drain waits for (ClusterEventTests.cs)
OctofleetAgent.ClusterSteps.Tests.ClusterEventTests.Run(Assert, repo);

Console.WriteLine(failures == 0 ? "All cluster step tests passed." : $"{failures} cluster step test(s) FAILED.");
return failures == 0 ? 0 : 1;

static string RenderStepText(System.Text.Json.Nodes.JsonNode node, Dictionary<string, (string One, string? Other)> templates)
{
    if (node is System.Text.Json.Nodes.JsonValue v)
        return v.GetValue<string>();
    var o = node.AsObject();
    if (o["j"] is { } sep)
        return string.Join(sep.GetValue<string>(), o["i"]!.AsArray().Select(i => RenderStepText(i!, templates)));
    var code = o["c"]!.GetValue<string>();
    if (!templates.TryGetValue(code, out var t))
        throw new InvalidOperationException($"unknown code {code}");
    var args = o["a"]!.AsObject();
    var template = t.Other == null ? t.One : args["count"] is System.Text.Json.Nodes.JsonValue c && c.GetValue<string>() == "1" ? t.One : t.Other;
    return System.Text.RegularExpressions.Regex.Replace(template, @"\{([A-Za-z][A-Za-z0-9]*)\}", m => args[m.Groups[1].Value] is { } a
        ? RenderStepText(a, templates) : throw new InvalidOperationException($"{code}: no {m.Groups[1].Value}"));
}

sealed class FixedReader(ClusterReadResult result) : IClusterReader
{
    public ClusterReadResult Read() => result;
}
