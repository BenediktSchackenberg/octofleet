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
public sealed record RunCheck(string Id, string Label, string Reads, string Value, string Expected, bool? Ok);

/// <summary>One step of one node: the action a real run would take (in words and as the PowerShell command an admin would
/// type), the checks with their values, the decision and its reason</summary>
public sealed record RunStepReport(string Step, string Action, string? Command, List<RunCheck> Checks, string Decision,
    string Reason, List<string>? Details = null);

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
}

/// <summary>A pretend job's payload (`cluster_pretend`): which run, which node, where it is in the order</summary>
/// <param name="Updates">the KB IDs the server would hand the node (approved, pending on it); null: not sent</param>
/// <param name="Next">the next node in the run's order (null: this is the last)</param>
public sealed record PretendRequest(string RunId, string Node, string? ClusterId, int Position, int Count, bool Last,
    int MaintenanceWaitSeconds, int HealthWaitMinutes, List<string>? Updates = null, string? Next = null)
{
    public const int MaxUpdates = 200;
    public const int DefaultMaintenanceWaitSeconds = 120;
    public const int DefaultHealthWaitMinutes = 60;
}

/// <summary>One query of the cluster read as reported (QueryCost)</summary>
public sealed record QueryCostReport(string Query, int Rows, long Ms, double? CpuMs, string? Error);
