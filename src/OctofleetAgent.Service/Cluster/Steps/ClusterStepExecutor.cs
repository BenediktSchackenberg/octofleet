using System.Diagnostics;
using System.Globalization;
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

    /// <summary>update_check (and the values at the end of wait_healthy): the node's build, pending restart and its
    /// Windows Update scan; null: update_check is refused (not readable here)</summary>
    public IUpdateStateReader? Updates { get; init; }
    /// <summary>Why a cancelled step was cancelled (the run's stop); null: the agent stops</summary>
    public Func<string?>? CancelledBecause { get; init; }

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
            var roles = DrainedRole.ParseList(root, "roles");
            HealthWaitSettings? wait = null;
            if (root.TryGetProperty("healthWait", out var hw) && hw.ValueKind == JsonValueKind.Object)
            {
                int H(string name, int fallback, int min, int max) =>
                    hw.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number && v.TryGetInt32(out var i) ? Math.Clamp(i, min, max) : fallback;
                var d = new HealthWaitSettings();
                wait = new HealthWaitSettings(H("minWaitSeconds", d.MinWaitSeconds, 0, 3600), H("healthyReads", d.HealthyReads, 1, 20),
                    H("readIntervalSeconds", d.ReadIntervalSeconds, 5, 600), H("stuckMinutes", d.StuckMinutes, 1, 600));
            }
            UpdateCheckRequest? check = null;
            if (root.TryGetProperty("updateCheck", out var uc) && uc.ValueKind == JsonValueKind.Object)
            {
                List<string> Kbs(string name) => uc.TryGetProperty(name, out var a) && a.ValueKind == JsonValueKind.Array
                    ? a.EnumerateArray().Where(e => e.ValueKind == JsonValueKind.String).Select(e => e.GetString()!.Trim())
                        .Where(k => k.Length is > 0 and <= 40).Distinct(StringComparer.OrdinalIgnoreCase).Take(UpdateCheckRequest.MaxKbs).ToList()
                    : new List<string>();
                check = new UpdateCheckRequest(
                    uc.TryGetProperty("buildBefore", out var bb) && bb.ValueKind == JsonValueKind.String ? bb.GetString() : null,
                    Kbs("installed"), Kbs("approved"),
                    uc.TryGetProperty("scanSeconds", out var ss) && ss.ValueKind == JsonValueKind.Number && ss.TryGetInt32(out var sec) ? Math.Clamp(sec, 30, 6 * 3600) : 1800,
                    uc.TryGetProperty("restartOnly", out var ro) && ro.ValueKind == JsonValueKind.True,
                    uc.TryGetProperty("cumulative", out var cu) && cu.ValueKind == JsonValueKind.Array ? Kbs("cumulative") : null);
            }
            return new StepRequest(runId, node.Trim(), Str("clusterId"), step, Int("attempt", 1, 1, 10),
                Int("timeoutSeconds", 600, 10, 24 * 3600), Int("pollSeconds", 15, 1, 300), mode, roles, wait, check);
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
                result.Log.Add(_now().UtcDateTime.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'", CultureInfo.InvariantCulture) + $" [{level}] {line}");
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
            // the run's stop (a cluster_cancel job) or the agent stopping: never undone, the node is left as it is
            var because = CancelledBecause?.Invoke();
            result.Result = StepResults.Cancelled;
            result.Reason = (because != null ? $"cancelled by the run's stop ({because})" : "cancelled: the agent is stopping") +
                            "; the node is left as it is";
            Log("warn", $"{tag}: {result.Reason}");
        }
        catch (Exception ex)
        {
            result.Result = StepResults.Failed;
            result.Reason = $"unexpected error: {ex.GetType().Name}: {ex.Message}; the node is left as it is";
            Log("error", $"{tag}: {result.Reason}");
        }
        if (result.Result is StepResults.Failed or StepResults.Refused or StepResults.Cancelled)
        {
            var (go, back) = ClusterStepRules.Manual(request.Step, request.Node, _lastS2d, request.Roles);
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
        result.Checks = ClusterStepRules.Preconditions(r.Step, s, r.Node, r.ClusterId, before.LocalName, r.Roles);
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
                s.Roles.Items!.Count(g => !g.IsCore && ClusterRunPlanner.Same(g.OwnerNode, r.Node)), s.S2d, own?.Total ?? 0, own?.InMaintenance ?? 0);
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

        if (r.Step == RunSteps.Drain)
            // every role on the node now (core groups too): what the drain moves, and what failback moves back
            result.Drained = s.Roles.Ok
                ? s.Roles.Items!.Where(g => ClusterRunPlanner.Same(g.OwnerNode, r.Node)).Select(g => new DrainedRole(g.Name, g.Type ?? 0, g.IsCore, g.State)).ToList()
                : null;
        if (r.Step == RunSteps.Drain && result.Drained == null)
        {
            Fail(StepResults.Refused, "the roles on the node were not read (failback would not know what to move back); nothing was done");
            return;
        }
        if (r.Step == RunSteps.WaitHealthy)
        {
            WaitHealthy(r, result, tag, deadline, ct);
            Local(result, tag);
            return;
        }
        if (r.Step == RunSteps.UpdateCheck)
        {
            UpdateCheck(r, result, tag, ct);
            return;
        }
        var command = ClusterStepRules.Command(r.Step, s, r.Node, out var skip, r.Roles);
        if (command == null)
        {
            result.Result = StepResults.Skipped;
            result.Reason = skip ?? "nothing to do";
            result.After = result.Before;
            return;
        }
        {
            result.Command = command;
            Log("info", $"{tag}: run [{command.Replace("\n", "; ")}]");
            var remaining = deadline - _now();
            var action = _actions.Run(command, remaining > TimeSpan.FromSeconds(10) ? remaining : TimeSpan.FromSeconds(10), ct);
            result.ExitCode = action.ExitCode;
            result.Output = string.IsNullOrWhiteSpace(action.Output) ? null : action.Output;
            result.Error = action.Error;
            Log(action.ExitCode == 0 ? "info" : "warn", $"{tag}: exit {action.ExitCode} in {action.DurationMs} ms" +
                (action.TimedOut ? " (time limit reached, stopped)" : "") +
                (result.Output != null ? $"; output: {result.Output.Replace("\n", " ")}" : "") +
                (action.Error != null ? $"; error output: {action.Error.Replace("\n", " ")}" : ""));
            // decided by the exit code and the time-limit flag, never by the (localized) error text
            if (action.TimedOut || action.ExitCode != 0)
            {
                var why = action.TimedOut ? $"the command did not finish within its time limit ({(int)remaining.TotalSeconds} s) and was stopped"
                    : action.ExitCode == ClusterActions.LanguageModeExit ? "PowerShell is locked down on the node (not FullLanguage: Constrained Language Mode, AppLocker or WDAC) - the command did not run"
                    : $"the command failed (exit {action.ExitCode}): {FirstLine(action.Error ?? action.Output)}";
                Fail(StepResults.Failed, $"{why}; the node is left as it is");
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
                var (done, value) = ClusterStepRules.Done(r.Step, now.Snapshot, r.Node, r.Roles);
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

    /// <summary>wait_healthy: a read every ReadIntervalSeconds, each logged, until the cluster is healthy for HealthyReads
    /// reads in a row (none counted before MinWaitSeconds), a repair failed or is stuck (stop at once), or the time is up</summary>
    private void WaitHealthy(StepRequest r, StepResult result, string tag, DateTimeOffset deadline, CancellationToken ct)
    {
        var settings = r.HealthWait ?? new HealthWaitSettings();
        var watch = new ClusterHealthWatch(settings, _now());
        result.Reads = new();
        _log("info", $"{tag}: wait until the cluster is healthy - {settings.HealthyReads} healthy reads in a row, {settings.ReadIntervalSeconds} s apart, " +
            $"none before {settings.MinWaitSeconds} s; a repair stuck for {settings.StuckMinutes} min or failed stops at once; at most {r.TimeoutSeconds} s");
        while (true)
        {
            ct.ThrowIfCancellationRequested();
            var read = Read();
            result.ReadMs += read.ReadMs;
            result.CpuMs += read.CpuMs;
            var now = _now();
            var (state, value) = watch.Observe(read.Snapshot, now);
            var line = $"{now.UtcDateTime.ToString("HH:mm:ss", CultureInfo.InvariantCulture)} {state switch { HealthState.Healthy => "healthy", HealthState.Failed => "FAILED", _ => "waiting" }}: " +
                       (read.Snapshot == null ? $"read failed ({read.Error})" : value);
            if (result.Reads.Count < MaxLogLines)
                result.Reads.Add(line);
            _log(state == HealthState.Failed ? "warn" : "info", $"{tag}: read - {line}");
            result.DoneValue = value;
            if (state == HealthState.Healthy)
            {
                result.Result = StepResults.Done;
                result.Reason = value;
                result.After = Summary(read.Snapshot!, r.Node);
                return;
            }
            if (state == HealthState.Failed)
            {
                result.Result = StepResults.Failed;
                result.Reason = $"{value}; the run stops here, the node is left as it is";
                if (read.Snapshot != null)
                    result.After = Summary(read.Snapshot, r.Node);
                return;
            }
            if (now >= deadline)
            {
                result.Result = StepResults.Failed;
                result.Reason = string.Create(CultureInfo.InvariantCulture, $"the cluster was not healthy within {r.TimeoutSeconds / 60} min: {value}; the node is left as it is");
                After(r, result, tag);
                return;
            }
            var pause = TimeSpan.FromSeconds(settings.ReadIntervalSeconds);
            var left = deadline - now;
            _sleep(left < pause ? (left > TimeSpan.Zero ? left : TimeSpan.Zero) : pause, ct);
        }
    }

    /// <summary>The node's own values at the end of wait_healthy (build, pending restart): a staged run checks with them
    /// that every node that installed has its restart pending - and none restarted by itself. Never fails the step.</summary>
    private void Local(StepResult result, string tag)
    {
        if (Updates == null)
            return;
        try
        {
            var local = Updates.ReadLocal();
            result.Build = local.Build;
            result.RestartPending = local.RestartPending;
            _log("info", $"{tag}: build {local.Build ?? "not read"}, restart pending {local.RestartPending switch { true => "yes", false => "no", null => "not read" }}");
        }
        catch (Exception ex)
        {
            _log("warn", $"{tag}: the node's build and pending restart were not read: {ex.GetType().Name}: {ex.Message}");
        }
    }

    /// <summary>update_check: a Windows Update scan from the node's own source within its time limit, then the checks
    /// (UpdateCheckRules). A failed one fails the step: the run stops before the roles move back.</summary>
    private void UpdateCheck(StepRequest r, StepResult result, string tag, CancellationToken ct)
    {
        if (Updates == null || r.UpdateCheck == null)
        {
            result.Result = StepResults.Refused;
            result.Reason = Updates == null ? "the update check cannot read Windows Update on this machine; nothing was done"
                : "the job carries no update check (what was installed, the build before); nothing was done";
            return;
        }
        _log("info", string.Create(CultureInfo.InvariantCulture,
            $"{tag}: Windows Update scan (at most {r.UpdateCheck.ScanSeconds} s), build before {r.UpdateCheck.BuildBefore ?? "not read"}, installed by the run: {(r.UpdateCheck.Installed.Count == 0 ? "none" : string.Join(", ", r.UpdateCheck.Installed))}"));
        var state = Updates.Scan(TimeSpan.FromSeconds(r.UpdateCheck.ScanSeconds), ct);
        ct.ThrowIfCancellationRequested();
        result.Build = state.Build;
        result.RestartPending = state.RestartPending;
        result.UpdateValues = UpdateCheckRules.Values(r.UpdateCheck, state);
        foreach (var value in result.UpdateValues)
            _log("info", $"{tag}: {value}");
        var checks = UpdateCheckRules.Checks(r.UpdateCheck, state);
        result.Checks.AddRange(checks);
        foreach (var check in checks)
            _log(check.Ok == false ? "warn" : "info", $"{tag}: check {check.Id} = {check.Value} (expected {check.Expected}) -> " +
                (check.Ok switch { true => "ok", false => "FAILED", null => "info" }));
        var failed = checks.FirstOrDefault(c => c.Ok == false);
        result.DoneValue = string.Join("; ", result.UpdateValues);
        if (failed != null)
        {
            result.Result = StepResults.Failed;
            result.Reason = $"{failed.Label}: {failed.Value} (expected {failed.Expected}); the roles are not moved back, the node is left as it is";
            return;
        }
        result.Result = StepResults.Done;
        result.Reason = r.UpdateCheck.Installed.Count == 0 ? $"no restart pending, nothing approved pending (build {state.Build ?? "-"})"
            : $"build {r.UpdateCheck.BuildBefore} -> {state.Build}, every installed update present, nothing approved pending, no restart pending";
        result.After = result.Before;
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
              $"storage jobs {(s.Jobs?.Ok == true ? s.Jobs.Items!.Count.ToString(CultureInfo.InvariantCulture) : "not read")}, " +
              $"disks in maintenance {(s.Disks?.Ok == true ? s.Disks.Items!.Sum(g => g.Maintenance).ToString(CultureInfo.InvariantCulture) : "not read")}";
        return new StateSummary(nodes,
            roles == null ? "not read" : roles.Count == 0 ? "none" : string.Join(", ", roles.Take(ClusterRunPlanner.MaxListed)) + (roles.Count > ClusterRunPlanner.MaxListed ? $" and {roles.Count - ClusterRunPlanner.MaxListed} more" : ""),
            s.S2d != true ? "-" : own == null ? "unknown" : $"{own.Maintenance} of {own.Total} In Maintenance Mode",
            storage, DateTimeOffset.UtcNow.UtcDateTime.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", CultureInfo.InvariantCulture));
    }

    private static string Describe(StateSummary s) => $"nodes: {s.Nodes}; roles on the node: {s.RolesOnTarget}; its disks: {s.TargetDisks}; storage: {s.Storage}";

    private static string FirstLine(string? text) => (text ?? "").Split('\n').FirstOrDefault(l => l.Trim().Length > 0)?.Trim() ?? "-";
}
