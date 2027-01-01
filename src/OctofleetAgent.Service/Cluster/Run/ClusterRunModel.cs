using System.Text.Json.Nodes;
using System.Text.Json.Serialization;

namespace OctofleetAgent.Service.Cluster.Run;

/// <summary>
/// A cluster-aware run (Octofleet's own, not Windows' Cluster-Aware Updating) as the agent of one node evaluates it. The
/// steps per node are those of a careful manual S2D patch procedure: checks, drain, storage maintenance mode, install,
/// restart, maintenance off, resume without failback, wait for the storage repair, failback, roles back to their first
/// preferred owner. Non-S2D clusters skip the storage steps and keep the role affinity steps.
/// </summary>
public static class RunSteps
{
    public const string Precheck = "precheck";
    public const string Drain = "drain";
    public const string MaintenanceOn = "maintenance_on";
    public const string Install = "install";
    public const string Restart = "restart";
    public const string MaintenanceOff = "maintenance_off";
    public const string Resume = "resume";
    public const string WaitHealthy = "wait_healthy";
    /// <summary>After the restart: a Windows Update scan and the checks that the updates are in (build, KBs, nothing
    /// pending, no restart pending)</summary>
    public const string UpdateCheck = "update_check";
    public const string Failback = "failback";
    public const string Rebalance = "rebalance";

    /// <summary>In the order a node goes through them</summary>
    public static readonly string[] All =
        { Precheck, Drain, MaintenanceOn, Install, Restart, MaintenanceOff, Resume, WaitHealthy, UpdateCheck, Failback, Rebalance };

    /// <summary>The steps that only S2D clusters have</summary>
    public static bool StorageOnly(string step) => step is MaintenanceOn or MaintenanceOff;
}

/// <summary>What a step's evaluation decided</summary>
public static class RunDecisions
{
    /// <summary>A real run would do this step</summary>
    public const string WouldDo = "would_do";
    /// <summary>Nothing to do (e.g. storage steps on a cluster without S2D, no role to move)</summary>
    public const string Skip = "skip";
    /// <summary>A check failed: a real run would stop here and leave the node as it is</summary>
    public const string WouldStop = "would_stop";
    /// <summary>A step after one that would stop</summary>
    public const string NotReached = "not_reached";
}

/// <summary>One check: what it reads (class/property or cmdlet), the value it read, what it expects, the verdict.
/// Ok null: shown for information, not a condition (e.g. "would be checked after the drain").</summary>
/// <param name="T">C7-1: the coded texts by field (label, reads, value, expected) for the UI's languages (RunText.cs);
/// null when none is coded</param>
/// <param name="Wait">C9-15: the check failed only because Windows is still working on the storage (a storage job New,
/// Starting or Running): the server waits and reads again (up to the healthy wait's limit) instead of stopping</param>
public sealed record RunCheck(string Id, string Label, string Reads, string Value, string Expected, bool? Ok, JsonObject? T = null,
    bool? Wait = null)
{
    /// <summary>A check whose texts are coded where they are made (a plain string: a name or value, shown as it is)</summary>
    public static RunCheck Of(string id, Tx label, Tx reads, Tx value, Tx expected, bool? ok) =>
        new(id, label.En, reads.En, value.En, expected.En, ok,
            Tx.Texts(("label", label), ("reads", reads), ("value", value), ("expected", expected)));

    /// <summary>One field as a text (its English and its code): label, reads, value or expected</summary>
    public Tx Text(string field) => Tx.From(field switch
    {
        "label" => Label, "reads" => Reads, "value" => Value, "expected" => Expected,
        _ => throw new ArgumentException(field),
    }, T?[field]);
}

/// <summary>One step of one node: the action a real run would take (in words and as the PowerShell command an admin would
/// type), the checks with their values, the decision and its reason</summary>
/// <param name="T">C7-1: the coded texts (action, reason, details - one per detail line, a value as a string) for the
/// UI's languages; null when none is coded. Change Action, Reason and Details only with WithAction/WithReason/WithDetails:
/// they keep the codes in step with the English.</param>
public sealed record RunStepReport(string Step, string Action, string? Command, List<RunCheck> Checks, string Decision,
    string Reason, List<string>? Details = null, JsonObject? T = null)
{
    public static RunStepReport Of(string step, Tx action, string? command, List<RunCheck> checks, string decision, Tx reason,
        List<Tx>? details = null) =>
        new RunStepReport(step, action.En, command, checks, decision, reason.En, details?.Select(d => d.En).ToList())
            .Coded(action, reason, details);

    [JsonIgnore] public Tx ActionText => Tx.From(Action, T?["action"]);
    [JsonIgnore] public Tx ReasonText => Tx.From(Reason, T?["reason"]);

    public List<Tx>? DetailTexts() => Details?.Select((d, i) => Tx.From(d, T?["details"] is JsonArray a && i < a.Count ? a[i] : null)).ToList();

    public RunStepReport WithAction(Tx action) => (this with { Action = action.En }).Coded(action, ReasonText, DetailTexts());
    public RunStepReport WithReason(Tx reason) => (this with { Reason = reason.En }).Coded(ActionText, reason, DetailTexts());
    public RunStepReport WithDetails(List<Tx>? details) =>
        (this with { Details = details?.Select(d => d.En).ToList() }).Coded(ActionText, ReasonText, details);

    private RunStepReport Coded(Tx action, Tx reason, List<Tx>? details)
    {
        var t = Tx.Texts(("action", action), ("reason", reason)) ?? new JsonObject();
        if (Tx.List(details) is { } list)
            t["details"] = list;
        return this with { T = t.Count == 0 ? null : t };
    }
}

/// <summary>A node's answer to a pretend job: per step what a real run WOULD do, with the evidence</summary>
public sealed class NodeRunReport
{
    public string Kind { get; set; } = "cluster_run_report";
    public int Version { get; set; } = 1;
    public string RunId { get; set; } = "";
    public string Mode { get; set; } = "pretend";
    public string Node { get; set; } = "";
    public string? Cluster { get; set; }
    public string? ClusterId { get; set; }
    public bool? S2d { get; set; }
    public string ReadAt { get; set; } = "";
    /// <summary>The first step that would stop, null: every step would run</summary>
    public string? StopStep { get; set; }
    public string? StopReason { get; set; }
    /// <summary>C7-1: the coded texts of the report (stopReason) for the UI's languages; null when none is coded</summary>
    public JsonObject? T { get; set; }

    /// <summary>The run stops at this step: its English reason and its code (T.stopReason)</summary>
    public void SetStop(string step, Tx reason)
    {
        StopStep = step;
        StopReason = reason.En;
        if (reason.Node != null)
            (T ??= new JsonObject())["stopReason"] = reason.Node.DeepClone();
        else
            T?.Remove("stopReason");
    }

    /// <summary>The job could not be evaluated: its English error and its code (T.error)</summary>
    public void SetError(Tx error)
    {
        Error = error.En;
        if (error.Node != null)
            (T ??= new JsonObject())["error"] = error.Node.DeepClone();
    }

    public Tx StopReasonText() => Tx.From(StopReason ?? "", T?["stopReason"]);

    public List<RunStepReport> Steps { get; set; } = new();
    /// <summary>The cost of the read-only checks: the cluster read (WMI) per part, all in all, and the agent's CPU time</summary>
    public long ReadMs { get; set; }
    public long PlanMs { get; set; }
    public long CpuMs { get; set; }
    public Dictionary<string, long> PartMs { get; set; } = new();
    /// <summary>The sum of the threads' CPU time of the read's own queries (CpuMs counts the whole agent process); null:
    /// not measured (an agent before round 5, or not Windows)</summary>
    public double? QueryCpuMs { get; set; }
    /// <summary>Each query of the read: class, rows, ms, its thread's CPU ms, error (C5-4)</summary>
    public List<QueryCostReport>? Queries { get; set; }
    public string? AgentVersion { get; set; }
    /// <summary>The lines this job wrote to Cluster.log (the agent log excerpt kept with the run)</summary>
    public List<string> Log { get; set; } = new();
    /// <summary>This node's own values as read now (memory, VMs with the memory a move needs, PowerShell lockdown): the
    /// server checks with them that the destinations can take the VMs</summary>
    public NodeLocalReport? Local { get; set; }
    /// <summary>A job that could not be evaluated at all (wrong node, unreadable payload): why</summary>
    public string? Error { get; set; }
    /// <summary>The node has nothing to install and no restart pending - it is not touched (every step skipped; a pretend
    /// run and a confirmed run's check before the drain); null otherwise</summary>
    public bool? Untouched { get; set; }
    /// <summary>When this machine booted (UTC, ISO 8601): the server checks with it that a restart happened</summary>
    public string? BootedAt { get; set; }
    /// <summary>A fresh pretend before a confirmation: the step it was asked for (the steps before it are left out)</summary>
    public string? From { get; set; }
    /// <summary>With From: what an admin types to continue or roll back when the run stops at that step (text, never run)</summary>
    public List<string> ManualContinue { get; set; } = new();
    public List<string> ManualRollback { get; set; } = new();
}

/// <summary>A pretend job's payload (`cluster_pretend`): which run, which node, where it is in the order</summary>
/// <param name="Updates">the KB IDs the server would hand the node (approved, pending on it); null: not sent</param>
/// <param name="Drained">a confirmed run's check before failback: the roles its drain moved from the node</param>
/// <param name="Next">the next node in the run's order (null: this is the last)</param>
public sealed record PretendRequest(string RunId, string Node, string? ClusterId, int Position, int Count, bool Last,
    int MaintenanceWaitSeconds, int HealthWaitMinutes, string? From = null, List<string>? Updates = null,
    List<DrainedRole>? Drained = null, string? Next = null)
{
    public const int MaxUpdates = 200;
    public const int DefaultMaintenanceWaitSeconds = 120;
    public const int DefaultHealthWaitMinutes = 60;
}

/// <summary>One query of the cluster read as reported (QueryCost)</summary>
public sealed record QueryCostReport(string Query, int Rows, long Ms, double? CpuMs, string? Error);

/// <summary>A changing step's payload (`cluster_step`, confirmed and automatic runs): which run, node and step. The agent
/// builds the command itself from the step and what it reads (ClusterStepRules); the server never sends a command.</summary>
/// <param name="Roles">failback: the roles the drain moved from the node (from the drain's result, kept by the server)</param>
/// <param name="HealthWait">wait_healthy: the minimum wait, the healthy reads in a row, their interval, when a repair is stuck</param>
public sealed record StepRequest(string RunId, string Node, string? ClusterId, string Step, int Attempt, int TimeoutSeconds,
    int PollSeconds = 15, string Mode = "confirm", List<DrainedRole>? Roles = null, HealthWaitSettings? HealthWait = null,
    UpdateCheckRequest? UpdateCheck = null);

/// <summary>update_check: what the server knows about the node's turn - its build before the run (the drain's check),
/// the KB IDs the install step installed, the KB IDs approved for it (none may still be pending), the scan's time limit;
/// RestartOnly: nothing was installed, the node restarted because a restart was pending</summary>
/// <summary>Cumulative (R3-1): the installed KBs that are OS cumulative updates - only they must raise Windows' build;
/// null (a server that does not send it): every installed KB counts (fail safe)</summary>
public sealed record UpdateCheckRequest(string? BuildBefore, List<string> Installed, List<string> Approved, int ScanSeconds,
    bool RestartOnly = false, List<string>? Cumulative = null)
{
    public const int MaxKbs = 200;
}

/// <summary>A role a drain moved from the node, with its state before the drain: failback moves exactly these back</summary>
public sealed record DrainedRole(string Name, int Type, bool Core, int? State)
{
    public const int MaxRoles = 1000;

    /// <summary>The list in a job's payload ([{name, type, core, state}]); null when there is none (unknown)</summary>
    public static List<DrainedRole>? ParseList(System.Text.Json.JsonElement root, string property)
    {
        if (!root.TryGetProperty(property, out var list) || list.ValueKind != System.Text.Json.JsonValueKind.Array)
            return null;
        static int? Int(System.Text.Json.JsonElement e, string name) =>
            e.TryGetProperty(name, out var v) && v.ValueKind == System.Text.Json.JsonValueKind.Number && v.TryGetInt32(out var i) ? i : null;
        return list.EnumerateArray()
            .Where(e => e.ValueKind == System.Text.Json.JsonValueKind.Object && e.TryGetProperty("name", out var n)
                        && n.ValueKind == System.Text.Json.JsonValueKind.String && n.GetString()!.Trim().Length > 0)
            .Select(e => new DrainedRole(e.GetProperty("name").GetString()!, Int(e, "type") ?? 0,
                e.TryGetProperty("core", out var c) && c.ValueKind == System.Text.Json.JsonValueKind.True, Int(e, "state")))
            .Take(MaxRoles).ToList();
    }
}

/// <summary>wait_healthy: no healthy read counts before MinWaitSeconds; healthy means HealthyReads reads in a row,
/// ReadIntervalSeconds apart; a repair job whose progress does not change for StuckMinutes is stuck</summary>
public sealed record HealthWaitSettings(int MinWaitSeconds = 60, int HealthyReads = 3, int ReadIntervalSeconds = 30, int StuckMinutes = 20);

/// <summary>The state around a step, short: per node its state, the roles on the target, its disks, storage health;
/// T (C7-1): the codes of nodes, rolesOnTarget, targetDisks and storage</summary>
public sealed record StateSummary(string Nodes, string RolesOnTarget, string TargetDisks, string Storage, string ReadAt, JsonObject? T = null)
{
    public static StateSummary Of(Tx nodes, Tx roles, Tx disks, Tx storage, string readAt) =>
        new(nodes.En, roles.En, disks.En, storage.En, readAt, Tx.Texts(("nodes", nodes), ("rolesOnTarget", roles), ("targetDisks", disks), ("storage", storage)));
}

/// <summary>A node's answer to a `cluster_step` job</summary>
public sealed class StepResult
{
    public string Kind { get; set; } = "cluster_step_result";
    public int Version { get; set; } = 1;
    public string RunId { get; set; } = "";
    public string Node { get; set; } = "";
    public string Step { get; set; } = "";
    public int Attempt { get; set; } = 1;
    /// <summary>done, skipped (nothing to do), refused (a precondition failed: nothing was done), failed (the command
    /// failed or the end state was not reached in time: the node is left as it is)</summary>
    public string Result { get; set; } = "failed";
    public string Reason { get; set; } = "";
    public string? Command { get; set; }
    public int? ExitCode { get; set; }
    /// <summary>The command's standard output and, apart, its error output (both cut at 4000 characters)</summary>
    public string? Output { get; set; }
    public string? Error { get; set; }
    public List<RunCheck> Checks { get; set; } = new();
    /// <summary>drain: the roles it moved from the node (all of them, core groups too) with their state before</summary>
    public List<DrainedRole>? Drained { get; set; }
    /// <summary>wait_healthy: each read with its value (time, healthy or the problems, the repair's progress)</summary>
    public List<string>? Reads { get; set; }
    /// <summary>wait_healthy and update_check: the node's own values at the end (registry: Windows' build, whether a
    /// restart is pending); null when not read</summary>
    public string? Build { get; set; }
    public bool? RestartPending { get; set; }
    /// <summary>wait_healthy: the servicing packages of cumulative updates that wait for the restart; null when not read
    /// (a staged run compares them before it restarts the node)</summary>
    public List<string>? PendingRollups { get; set; }
    /// <summary>update_check: each value before -> after (build, updates, the pending restart, the scan)</summary>
    public List<string>? UpdateValues { get; set; }
    /// <summary>The end state the step waited for, and the value at the end</summary>
    public string? DoneValue { get; set; }
    public StateSummary? Before { get; set; }
    public StateSummary? After { get; set; }
    public List<string> ManualContinue { get; set; } = new();
    public List<string> ManualRollback { get; set; } = new();
    public long DurationMs { get; set; }
    public long ReadMs { get; set; }
    public long CpuMs { get; set; }
    public string? BootedAt { get; set; }
    public string? AgentVersion { get; set; }
    public List<string> Log { get; set; } = new();
    /// <summary>C7-1: the codes of reason, doneValue, reads, updateValues (the English stays in the fields)</summary>
    public JsonObject? T { get; set; }

    public void SetReason(Tx reason) => Set("reason", () => Reason = reason.En, reason);
    public void SetDoneValue(Tx value) => Set("doneValue", () => DoneValue = value.En, value);
    public void SetReads(List<Tx> reads) => SetList("reads", () => Reads = reads.Select(r => r.En).ToList(), reads);
    public void SetUpdateValues(List<Tx> values) => SetList("updateValues", () => UpdateValues = values.Select(v => v.En).ToList(), values);
    public Tx ReasonText() => Tx.From(Reason, T?["reason"]);
    public Tx DoneValueText() => Tx.From(DoneValue ?? "", T?["doneValue"]);

    private void Set(string field, Action set, Tx text)
    {
        set();
        if (text.Node != null)
            (T ??= new JsonObject())[field] = text.Node.DeepClone();
        else
            T?.Remove(field);
    }
    private void SetList(string field, Action set, List<Tx> items)
    {
        set();
        if (Tx.List(items) is { } list)
            (T ??= new JsonObject())[field] = list;
        else
            T?.Remove(field);
    }
}

public static class StepResults
{
    /// <summary>cancelled: a step that runs in the background (wait_healthy, update_check) was cancelled - by the run's
    /// stop (a cluster_cancel job) or because the agent stops; the node is left as it is</summary>
    public const string Done = "done", Skipped = "skipped", Refused = "refused", Failed = "failed", Cancelled = "cancelled";
}
