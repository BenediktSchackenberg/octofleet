using System.Diagnostics;
using System.Globalization;
using System.Text.Json;

namespace OctofleetAgent.Service.Cluster.Run;

/// <summary>What the pretend run may use to look at the cluster: reading only. There is no method here that changes
/// anything, and the pretend executor gets nothing else.</summary>
public interface IClusterReader
{
    ClusterReadResult Read();
}

/// <summary>The cluster as read now (null when it could not be read: why in Error), this machine's name and the cost:
/// CpuMs is the agent process's CPU time during the read (every thread of the agent), QueryCpuMs the sum of the threads'
/// CPU time of the read's own queries (null: not measured), Queries each query's cost</summary>
public sealed record ClusterReadResult(ClusterSnapshot? Snapshot, string LocalName, string? Error, long ReadMs, long CpuMs,
    string? BootedAt = null)
{
    public IReadOnlyList<QueryCost>? Queries { get; init; }
    public double? QueryCpuMs { get; init; }
}

/// <summary>
/// The pretend run on the agent (job type <c>cluster_pretend</c>): reads the cluster (IClusterReader - WMI SELECTs only)
/// and says per step what a real run WOULD do, with every check, the value it read and the decision. Nothing else.
///
/// Why it cannot change anything, by construction: this class only gets an <see cref="IClusterReader"/>; it never starts
/// a process, never calls a WMI method and never restarts. The commands in its report are text for the admin to compare
/// with their own scripts. The test project that compiles it (OctofleetAgent.ClusterRun.Tests) does not compile any code
/// that changes a cluster, so a reference to such code would not even build, and a test scans these files for the APIs
/// that could change something. A payload that asks for any mode other than "pretend" is refused.
///
/// Logging: every check with its value, every decision with its reason, the cost; written through <c>log</c> (Cluster.log
/// on the agent) and kept in the report (the run's agent log excerpt). Names and states only - nothing secret.
/// </summary>
public static class ClusterPretendExecutor
{
    public const string CommandType = "cluster_pretend";
    public const string Mode = "pretend";
    /// <summary>The log lines kept in the report (Cluster.log on the node has them all)</summary>
    public const int MaxLogLines = 300;
    /// <summary>The most query costs a report carries (a read makes about 30; a 16-node fallback up to 16 more)</summary>
    public const int MaxQueries = 80;

    public static PretendRequest? Parse(string payload, out string? error)
    {
        error = null;
        try
        {
            using var doc = JsonDocument.Parse(payload);
            var root = doc.RootElement;
            string? Str(string name) => root.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;
            int Int(string name, int fallback, int min, int max) =>
                root.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number && v.TryGetInt32(out var i) ? Math.Clamp(i, min, max) : fallback;
            var mode = Str("mode");
            if (mode != Mode)
            {
                error = $"refused: a {CommandType} job only pretends (mode \"{Mode}\"), this one asks for \"{mode ?? "-"}\"";
                return null;
            }
            var runId = Str("runId");
            var node = Str("node");
            if (string.IsNullOrWhiteSpace(runId) || string.IsNullOrWhiteSpace(node))
            {
                error = "refused: the job names no run or no node";
                return null;
            }
            return new PretendRequest(runId, node.Trim(), Str("clusterId"), Int("position", 1, 1, 64), Int("count", 1, 1, 64),
                root.TryGetProperty("last", out var last) && last.ValueKind == JsonValueKind.True,
                Int("maintenanceWaitSeconds", PretendRequest.DefaultMaintenanceWaitSeconds, 10, 3600),
                Int("healthWaitMinutes", PretendRequest.DefaultHealthWaitMinutes, 1, 1440),
                Str("from") is { } from && RunSteps.All.Contains(from) && from != RunSteps.Precheck ? from : null,
                root.TryGetProperty("updates", out var updates) && updates.ValueKind == JsonValueKind.Array
                    ? updates.EnumerateArray().Where(u => u.ValueKind == JsonValueKind.String).Select(u => u.GetString()!.Trim())
                        .Where(u => u.Length is > 0 and <= 40).Distinct().Take(PretendRequest.MaxUpdates).ToList()
                    : null,
                DrainedRole.ParseList(root, "drained"),
                Str("next") is { Length: > 0 } next ? next.Trim() : null);
        }
        catch (JsonException ex)
        {
            error = $"refused: the job's payload is not readable ({ex.Message})";
            return null;
        }
    }

    /// <summary>Evaluates the job; never throws. log(level, line): "info" / "warn" / "error".</summary>
    public static NodeRunReport Run(string payload, IClusterReader reader, Action<string, string> log, string? agentVersion)
    {
        var request = Parse(payload, out var error);
        var report = new NodeRunReport { AgentVersion = agentVersion, ReadAt = Now() };
        void Log(string level, string line)
        {
            // Cluster.log gets every line; the report keeps the first MaxLogLines (the excerpt kept with the run)
            if (report.Log.Count < MaxLogLines)
                report.Log.Add($"{Now()} [{level}] {line}");
            else if (report.Log.Count == MaxLogLines)
                report.Log.Add($"{Now()} [info] ... more lines in Cluster.log on the node");
            log(level, line);
        }
        if (request == null)
        {
            report.Error = error;
            Log("error", $"Pretend job {error}");
            return report;
        }
        report.RunId = request.RunId;
        report.Node = request.Node;
        var tag = $"Run {request.RunId} node {request.Node} (pretend, {request.Position}/{request.Count})";
        Log("info", $"{tag}: start - read-only checks only, nothing on this cluster is changed");

        ClusterReadResult read;
        try
        {
            read = reader.Read();
        }
        catch (Exception ex)
        {
            read = new ClusterReadResult(null, "", $"{ex.GetType().Name}: {ex.Message}", 0, 0);
        }
        report.ReadMs = read.ReadMs;
        report.CpuMs = read.CpuMs;
        if (read.Snapshot == null)
        {
            report.SetError(Tx.Of("report.not_read", "the cluster could not be read: {error}",
                ("error", read.Error == null ? Tx.Of("report.no_answer", "no answer") : read.Error)));
            Log("error", $"{tag}: {report.Error}");
            return report;
        }
        report.PartMs = read.Snapshot.PartMs;
        Log("info", $"{tag}: cluster {read.Snapshot.Name ?? "-"} read in {read.ReadMs} ms (agent CPU {CpuTime.Text(read.CpuMs)}" +
            (read.QueryCpuMs is { } own ? $", the read's own queries {CpuTime.Text(own)}" : "") + "): " +
            string.Join(", ", read.Snapshot.PartMs.Select(p => $"{p.Key} {p.Value} ms")));
        if (read.Queries is { Count: > 0 } queries)
            Log("info", $"{tag}: queries ({queries.Count}): {QueryCosts.Text(queries)}");

        var watch = Stopwatch.StartNew();
        var plan = ClusterRunPlanner.Evaluate(read.Snapshot, request, read.LocalName);
        ClusterStepRules.MarkStorageWaits(plan, read.Snapshot);
        watch.Stop();
        plan.AgentVersion = agentVersion;
        plan.ReadAt = report.ReadAt;
        plan.ReadMs = read.ReadMs;
        plan.CpuMs = read.CpuMs;
        plan.PlanMs = watch.ElapsedMilliseconds;
        plan.PartMs = read.Snapshot.PartMs;
        plan.QueryCpuMs = read.QueryCpuMs is { } q ? Math.Round(q, 1) : null;
        plan.Queries = read.Queries?.Take(MaxQueries).Select(c => new QueryCostReport(c.Query, c.Rows, c.Ms,
            c.CpuMs is { } cpu ? Math.Round(cpu, 1) : null, c.Error?.Length > 200 ? c.Error[..200] : c.Error)).ToList();
        plan.Local = read.Snapshot.Local;
        plan.BootedAt = read.BootedAt;
        plan.Log = report.Log;
        if (plan.Local is { } local)
        {
            static string YesNo(bool? value, string yes, string no) => value switch { true => yes, false => no, null => "not read" };
            var vmText = local.HyperV == false ? "no Hyper-V"
                : local.Vms == null ? $"VMs not read: {local.VmsError}"
                : $"{local.Vms.Count.ToString(CultureInfo.InvariantCulture)} {(local.Vms.Count == 1 ? "VM" : "VMs")}: " + string.Join(", ", local.Vms.Take(ClusterRunPlanner.MaxListed).Select(v =>
                    $"{v.Name} {v.StateName} needs {v.NeededMb?.ToString(CultureInfo.InvariantCulture) ?? "?"} MB{(v.Estimated ? " (startup)" : "")}, stop action {v.StopActionName ?? "unknown"}"));
            var pending = YesNo(local.RestartPending, "yes (" + string.Join("; ", local.RestartReasons) + ")", "no");
            Log("info", $"{tag}: node values - memory {local.FreeMb?.ToString(CultureInfo.InvariantCulture) ?? "?"} of " +
                $"{local.TotalMb?.ToString(CultureInfo.InvariantCulture) ?? "?"} MB free; {vmText}; PowerShell: {local.Policy.Reason}; " +
                (local.HyperV == false ? "" : $"Hyper-V {YesNo(local.HyperV, "yes", "no")}; ") + $"build {local.Build ?? "not read"}; restart pending {pending}; " +
                $"updates from {local.UpdateSource ?? "not read"}; {local.AutoUpdate ?? "Windows Update policy not read"}; " +
                $"Exchange {YesNo(local.Exchange, "installed", "no")}; access point {local.AccessPoint?.ToString(CultureInfo.InvariantCulture) ?? "not read"}");
        }
        foreach (var step in plan.Steps)
        {
            foreach (var check in step.Checks)
                Log(check.Ok == false ? "warn" : "info",
                    $"{tag} {step.Step}: check {check.Id} = {check.Value} (expected {check.Expected}; reads {check.Reads}) -> " +
                    (check.Ok switch { true => "ok", false => check.Wait == true ? "FAILED - storage still working, the server waits" : "FAILED", null => "info" }));
            foreach (var detail in step.Details ?? new())
                Log("info", $"{tag} {step.Step}: {detail}");
            Log(step.Decision == RunDecisions.WouldStop ? "warn" : "info",
                $"{tag} {step.Step}: decision {step.Decision} - {step.Action}" +
                (step.Command != null ? $" [{step.Command.Replace("\n", "; ")}]" : "") + $"; reason: {step.Reason}");
        }
        Log(plan.StopStep == null ? "info" : "warn", plan.StopStep == null
            ? $"{tag}: done - a real run would go through every step (planned in {plan.PlanMs} ms)"
            : $"{tag}: done - a real run would stop at {plan.StopStep}: {plan.StopReason}");
        return plan;
    }

    private static string Now() => DateTimeOffset.UtcNow.ToString("yyyy-MM-ddTHH:mm:ss.fffZ", CultureInfo.InvariantCulture);
}
