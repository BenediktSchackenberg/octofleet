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

var clock = new DateTimeOffset(2026, 12, 17, 9, 0, 0, TimeSpan.Zero);
var sleeps = new List<TimeSpan>();
var logs = new List<string>();
var restarts = new List<ClusterRestartPermit>();
string? restartAnswer = null;
ClusterStepExecutor Executor(FakeCluster c) => new(c, c, permit => { restarts.Add(permit); return restartAnswer; },
    (pause, _) => { sleeps.Add(pause); clock += pause; }, () => clock, (level, line) => logs.Add($"[{level}] {line}"));
string Payload(string node, string step, string clusterId = FakeCluster.S2dId, int timeout = 600, string mode = "confirm") =>
    JsonSerializer.Serialize(new { runId = "run-7", node, clusterId, step, attempt = 1, timeoutSeconds = timeout, pollSeconds = 15, mode });
StepResult RunStep(FakeCluster c, string node, string step, int timeout = 600, string? clusterId = null)
{
    c.Local = node;
    return Executor(c).Run(Payload(node, step, clusterId ?? c.Id, timeout), "0.12.3.0", CancellationToken.None);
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
var failback = RunStep(s2d, "S2N2", RunSteps.Failback);
Assert(failback.Result == StepResults.Done && s2d.Roles.Single(r => r.Name == "VM1").Owner == "S2N2", "failback: VM1 back on S2N2");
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
Assert(Executor(wrongNode).Run(Payload("S2N2", RunSteps.Drain), null, CancellationToken.None).Result == StepResults.Refused && wrongNode.Commands.Count == 0,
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
Assert(RunStep(fs, "FSN1", RunSteps.MaintenanceOn) is { Result: "skipped" } sk && sk.Reason == "the cluster has no S2D", "no S2D: storage maintenance skipped");
Assert(RunStep(fs, "FSN1", RunSteps.Restart).Result == StepResults.Done && restarts.Last() is { S2d: false, Disks: 0 }, "no S2D: restart with a permit without disks");
Assert(RunStep(fs, "FSN1", RunSteps.MaintenanceOff).Result == StepResults.Skipped, "no S2D: maintenance off skipped");
Assert(RunStep(fs, "FSN1", RunSteps.Resume).Result == StepResults.Done && fs.Roles.Single(r => r.Name == "FS-DATA").Owner == "FSN2", "resume: FS-DATA stays on FSN2");
Assert(RunStep(fs, "FSN1", RunSteps.WaitHealthy) is { Result: "done" } w && w.DoneValue == "every node Up", "wait without S2D: every node Up");
Assert(RunStep(fs, "FSN1", RunSteps.Failback).Result == StepResults.Done && fs.Roles.Single(r => r.Name == "FS-DATA").Owner == "FSN1",
    "failback: the file server role back on the node it prefers (backups run there)");
var fs2 = FakeCluster.FileServer();
fs2.Roles.Single(r => r.Name == "FS-DATA").Owner = "FSN2";
var fsReb = RunStep(fs2, "FSN2", RunSteps.Rebalance);
Assert(fsReb.Result == StepResults.Done && fs2.Commands.Single() == "Move-ClusterGroup -Name 'FS-DATA' -Node 'FSN1' -ErrorAction Stop | Out-Null",
    "rebalance: Move-ClusterGroup for a role that is not a VM");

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
Assert(Executor(any).Run(Payload("S2N2", RunSteps.Drain, mode: "pretend"), null, CancellationToken.None).Result == StepResults.Refused, "a step job in pretend mode: refused");
Assert(Executor(any).Run(Payload("S2N2", RunSteps.Install), null, CancellationToken.None).Result == StepResults.Refused, "install is not an agent step: refused");
Assert(Executor(any).Run("{not json", null, CancellationToken.None).Result == StepResults.Refused && any.Commands.Count == 0, "an unreadable payload: refused");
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

// === the job route: cluster_step has its own path, before any pre/post script or the script runner ===
var repo = AppContext.BaseDirectory;
while (!File.Exists(Path.Combine(repo, "src/OctofleetAgent.Service/JobPoller.cs")))
    repo = Path.GetDirectoryName(repo)!;
var poller = File.ReadAllText(Path.Combine(repo, "src/OctofleetAgent.Service/JobPoller.cs"));
Assert(poller.IndexOf("ExecuteClusterStepAsync(baseUrl, job, ct)", StringComparison.Ordinal) is > 0 and var at
    && at < poller.IndexOf("job.PreScript", StringComparison.Ordinal) && poller.Contains("RestartCaller.ClusterRun, _clusterRunLogger, out _, permit)"),
    "JobPoller: cluster_step before any pre/post script; its restart goes through the guard with the permit");
var restartSource = File.ReadAllText(Path.Combine(repo, "src/OctofleetAgent.Service/SystemRestart.cs"));
Assert(restartSource.Contains("if (RefusedOnCluster(caller, logger, permit) is { } refusal)"), "SystemRestart asks the guard with the permit right before the call");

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

Console.WriteLine(failures == 0 ? "All cluster step tests passed." : $"{failures} cluster step test(s) FAILED.");
return failures == 0 ? 0 : 1;
