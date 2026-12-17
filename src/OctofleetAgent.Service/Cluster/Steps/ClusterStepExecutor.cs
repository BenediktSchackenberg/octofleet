using System.Diagnostics;
using System.Text.Json;
using OctofleetAgent.Service.Cluster.Run;

namespace OctofleetAgent.Service.Cluster.Steps;

/// <summary>
/// One changing step of a confirmed (or automatic) cluster run on this node (job type `cluster_step`). In this order:
/// 1. read the cluster; the step's preconditions (Run/ClusterStepRules - the same the admin saw in the fresh pretend
///    before the click) must all hold, else the step is refused and nothing is done;
/// 2. run the step's one command (built here from what was read; the server sends only the step), or for the restart:
///    restart with a permit the restart guard checks once more;
/// 3. read again until the step's end state is reached or its time is up (a wait with a pause between reads, never a
///    busy loop) - a step that does not reach it fails;
/// 4. read the state after. A failure leaves the node as it is (never undone) and returns the commands to continue or
///    to roll back by hand.
/// Every check, value, command, result and duration goes to Cluster.log. No secrets: cluster, node, role and disk names.
/// </summary>
public sealed class ClusterStepExecutor
{
    public const string CommandType = "cluster_step";
    public const int MaxLogLines = 300;
    /// <summary>The grace period of the restart: the result is sent before Windows goes down</summary>
    public const int RestartGraceSeconds = 30;

    private readonly IClusterReader _reader;
    private readonly IClusterActions _actions;
    private readonly Func<ClusterRestartPermit, string?> _restart;
    private readonly Action<TimeSpan, CancellationToken> _sleep;
    private readonly Func<DateTimeOffset> _now;
    private readonly Action<string, string> _log;

    /// <param name="restart">restarts with the permit; null when initiated, else why not (the guard's refusal, an error)</param>
    public ClusterStepExecutor(IClusterReader reader, IClusterActions actions, Func<ClusterRestartPermit, string?> restart,
        Action<TimeSpan, CancellationToken> sleep, Func<DateTimeOffset> now, Action<string, string> log)
    {
        _reader = reader;
        _actions = actions;
        _restart = restart;
        _sleep = sleep;
        _now = now;
        _log = log;
    }

    public static StepRequest? Parse(string payload, out string? error)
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
            if (mode is not ("confirm" or "auto"))
            {
                error = $"refused: a {CommandType} job belongs to a confirmed or automatic run, this one says \"{mode ?? "-"}\"";
                return null;
            }
            var runId = Str("runId");
            var node = Str("node");
            var step = Str("step");
            if (string.IsNullOrWhiteSpace(runId) || string.IsNullOrWhiteSpace(node) || step == null || !ClusterStepRules.AgentSteps.Contains(step))
            {
                error = $"refused: the job names no run, no node or no step the agent runs ({step ?? "-"})";
                return null;
            }
            return new StepRequest(runId, node.Trim(), Str("clusterId"), step, Int("attempt", 1, 1, 10),
                Int("timeoutSeconds", 600, 10, 24 * 3600), Int("pollSeconds", 15, 1, 300), mode);
        }
        catch (JsonException ex)
        {
            error = $"refused: the job's payload is not readable ({ex.Message})";
            return null;
        }
    }

    /// <summary>Runs the step; never throws (a cancelled job is a failed step)</summary>
    public StepResult Run(string payload, string? agentVersion, CancellationToken ct)
    {
        var watch = Stopwatch.StartNew();
        var result = new StepResult { AgentVersion = agentVersion };
        void Log(string level, string line)
        {
            if (result.Log.Count < MaxLogLines)
                result.Log.Add($"{_now():yyyy-MM-ddTHH:mm:ss.fffZ} [{level}] {line}");
            _log(level, line);
        }
        var request = Parse(payload, out var error);
        if (request == null)
        {
            result.Result = StepResults.Refused;
            result.Reason = error ?? "refused";
            Log("error", $"Cluster step {result.Reason}");
            return result;
        }
        result.RunId = request.RunId;
        result.Node = request.Node;
        result.Step = request.Step;
        result.Attempt = request.Attempt;
        var tag = $"Run {request.RunId} node {request.Node} step {request.Step} ({request.Mode}, attempt {request.Attempt})";
        try
        {
            Execute(request, result, tag, Log, ct);
        }
        catch (OperationCanceledException)
        {
            result.Result = StepResults.Failed;
            result.Reason = "the job was cancelled (agent stopping); the node is left as it is";
            Log("warn", $"{tag}: {result.Reason}");
        }
        catch (Exception ex)
        {
            result.Result = StepResults.Failed;
            result.Reason = $"unexpected error: {ex.GetType().Name}: {ex.Message}; the node is left as it is";
            Log("error", $"{tag}: {result.Reason}");
        }
        if (result.Result is StepResults.Failed or StepResults.Refused)
        {
            var (go, back) = ClusterStepRules.Manual(request.Step, request.Node, _lastS2d);
            result.ManualContinue = go;
            result.ManualRollback = back;
        }
        result.DurationMs = watch.ElapsedMilliseconds;
        Log(result.Result is StepResults.Done or StepResults.Skipped ? "info" : "warn",
            $"{tag}: {result.Result} in {result.DurationMs} ms - {result.Reason}");
        return result;
    }

    private bool? _lastS2d;

    private ClusterReadResult Read()
    {
        ClusterReadResult read;
        try
        {
            read = _reader.Read();
        }
        catch (Exception ex)
        {
            read = new ClusterReadResult(null, "", $"{ex.GetType().Name}: {ex.Message}", 0, 0);
        }
        if (read.Snapshot != null)
            _lastS2d = read.Snapshot.S2d;
        return read;
    }

    private void Execute(StepRequest r, StepResult result, string tag, Action<string, string> log, CancellationToken ct)
    {
        Log("info", $"{tag}: start");
        var before = Read();
        result.ReadMs += before.ReadMs;
        result.CpuMs += before.CpuMs;
        result.BootedAt = before.BootedAt;
        if (before.Snapshot == null)
        {
            Fail(StepResults.Refused, $"the cluster could not be read: {before.Error ?? "no answer"}; nothing was done");
            return;
        }
        var s = before.Snapshot;
        result.Before = Summary(s, r.Node);
        Log("info", $"{tag}: before - {Describe(result.Before)}");

        // 1. the preconditions (as shown before the click)
        result.Checks = ClusterStepRules.Preconditions(r.Step, s, r.Node, r.ClusterId, before.LocalName);
        foreach (var check in result.Checks)
            Log(check.Ok == false ? "warn" : "info", $"{tag}: check {check.Id} = {check.Value} (expected {check.Expected}; reads {check.Reads}) -> " +
                (check.Ok switch { true => "ok", false => "FAILED", null => "info" }));
        var failed = result.Checks.FirstOrDefault(c => c.Ok == false);
        if (failed != null)
        {
            Fail(StepResults.Refused, $"{failed.Label}: {failed.Value} (expected {failed.Expected}); nothing was done");
            return;
        }

        var deadline = _now() + TimeSpan.FromSeconds(r.TimeoutSeconds);
        // 2. the action
        if (r.Step == RunSteps.Restart)
        {
            var own = s.Disks?.Ok == true ? s.Disks.Items!.FirstOrDefault(g => ClusterRunPlanner.Same(g.Name, r.Node)) : null;
            var target = s.Nodes.Items!.First(n => ClusterRunPlanner.Same(n.Name, r.Node));
            var permit = new ClusterRestartPermit(r.RunId, r.Node, _now(), target.State == ClusterRunPlanner.NodePaused,
                s.Roles.Items!.Count(g => !g.IsCore && ClusterRunPlanner.Same(g.OwnerNode, r.Node)), s.S2d, own?.Total ?? 0, own?.Maintenance ?? 0);
            result.Command = $"restart in {RestartGraceSeconds} s (InitiateShutdownW, planned; the restart guard checks the permit)";
            Log("info", $"{tag}: restart with permit (paused {permit.Paused}, roles {permit.RolesOwned}, disks in maintenance {permit.DisksInMaintenance} of {permit.Disks})");
            var refusal = _restart(permit);
            if (refusal != null)
            {
                Fail(StepResults.Failed, $"the restart was not initiated: {refusal}");
                return;
            }
            result.Result = StepResults.Done;
            result.Reason = $"restart initiated (in {RestartGraceSeconds} s); the server waits for the node to come back";
            result.After = result.Before;
            return;
        }

        var command = ClusterStepRules.Command(r.Step, s, r.Node, out var skip);
        if (command == null && r.Step != RunSteps.WaitHealthy)
        {
            result.Result = StepResults.Skipped;
            result.Reason = skip ?? "nothing to do";
            result.After = result.Before;
            return;
        }
        if (command != null)
        {
            result.Command = command;
            Log("info", $"{tag}: run [{command.Replace("\n", "; ")}]");
            var remaining = deadline - _now();
            var action = _actions.Run(command, remaining > TimeSpan.FromSeconds(10) ? remaining : TimeSpan.FromSeconds(10), ct);
            result.ExitCode = action.ExitCode;
            result.Output = string.Join("\n", new[] { action.Output, action.Error }.Where(x => !string.IsNullOrWhiteSpace(x)));
            Log(action.ExitCode == 0 ? "info" : "warn", $"{tag}: exit {action.ExitCode} in {action.DurationMs} ms" +
                (action.Error != null ? $": {action.Error.Replace("\n", " ")}" : ""));
            if (action.ExitCode != 0)
            {
                Fail(StepResults.Failed, $"the command failed (exit {action.ExitCode}): {FirstLine(action.Error ?? action.Output)}; the node is left as it is");
                After(r, result, tag);
                return;
            }
        }

        // 3. wait for the end state
        while (true)
        {
            ct.ThrowIfCancellationRequested();
            var now = Read();
            result.ReadMs += now.ReadMs;
            result.CpuMs += now.CpuMs;
            if (now.Snapshot != null)
            {
                var (done, value) = ClusterStepRules.Done(r.Step, now.Snapshot, r.Node);
                result.DoneValue = value;
                Log(done ? "info" : "info", $"{tag}: end state {(done ? "reached" : "not yet")}: {value}");
                if (done)
                {
                    result.Result = StepResults.Done;
                    result.Reason = value;
                    result.After = Summary(now.Snapshot, r.Node);
                    Log("info", $"{tag}: after - {Describe(result.After)}");
                    return;
                }
            }
            else
                Log("warn", $"{tag}: read failed while waiting: {now.Error}");
            if (_now() >= deadline)
            {
                Fail(StepResults.Failed, $"the end state was not reached within {r.TimeoutSeconds} s: {result.DoneValue ?? "not read"}; the node is left as it is");
                After(r, result, tag);
                return;
            }
            var pause = TimeSpan.FromSeconds(r.PollSeconds);
            var left = deadline - _now();
            _sleep(left < pause ? (left > TimeSpan.Zero ? left : TimeSpan.Zero) : pause, ct);
        }

        void Fail(string kind, string reason)
        {
            result.Result = kind;
            result.Reason = reason;
        }
        void Log(string level, string line) => log(level, line);
    }

    private void After(StepRequest r, StepResult result, string tag)
    {
        var after = Read();
        if (after.Snapshot != null)
        {
            result.After = Summary(after.Snapshot, r.Node);
            _log("info", $"{tag}: after - {Describe(result.After)}");
        }
    }

    public static StateSummary Summary(ClusterSnapshot s, string node)
    {
        var nodes = s.Nodes.Ok ? string.Join(", ", s.Nodes.Items!.Select(n => $"{n.Name} {n.StateName}" + (n.Drain is 1 or 3 ? $" (drain {n.DrainName})" : ""))) : "not read";
        var roles = s.Roles.Ok ? s.Roles.Items!.Where(g => !g.IsCore && ClusterRunPlanner.Same(g.OwnerNode, node)).Select(g => g.Name).ToList() : null;
        var own = s.Disks?.Ok == true ? s.Disks.Items!.FirstOrDefault(g => ClusterRunPlanner.Same(g.Name, node)) : null;
        var storage = s.S2d != true ? "no S2D"
            : $"virtual disks {(s.VirtualDisks?.Ok == true ? $"{s.VirtualDisks.Items!.Count(ClusterRunPlanner.VirtualDiskOk)} of {s.VirtualDisks.Items!.Count} Healthy/OK" : "not read")}, " +
              $"storage jobs {(s.Jobs?.Ok == true ? s.Jobs.Items!.Count.ToString() : "not read")}, " +
              $"disks in maintenance {(s.Disks?.Ok == true ? s.Disks.Items!.Sum(g => g.Maintenance).ToString() : "not read")}";
        return new StateSummary(nodes,
            roles == null ? "not read" : roles.Count == 0 ? "none" : string.Join(", ", roles.Take(ClusterRunPlanner.MaxListed)) + (roles.Count > ClusterRunPlanner.MaxListed ? $" and {roles.Count - ClusterRunPlanner.MaxListed} more" : ""),
            s.S2d != true ? "-" : own == null ? "unknown" : $"{own.Maintenance} of {own.Total} In Maintenance Mode",
            storage, DateTimeOffset.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ"));
    }

    private static string Describe(StateSummary s) => $"nodes: {s.Nodes}; roles on the node: {s.RolesOnTarget}; its disks: {s.TargetDisks}; storage: {s.Storage}";

    private static string FirstLine(string? text) => (text ?? "").Split('\n').FirstOrDefault(l => l.Trim().Length > 0)?.Trim() ?? "-";
}
