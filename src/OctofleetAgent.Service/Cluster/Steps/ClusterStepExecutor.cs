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

    /// <summary>drain: what still waits on the node, and where to tell it (DrainWatch); null: not shown</summary>
    public Func<string, DrainState?>? ReadDrain { get; init; }
    public Func<DrainState, bool>? DrainProgress { get; init; }
    public TimeSpan? DrainInterval { get; init; }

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

    public static StepRequest? Parse(string payload, out Tx? error)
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
                error = Tx.Of("exec.refused_mode", "refused: a {type} job belongs to a confirmed or automatic run, this one says \"{mode}\"", ("type", CommandType), ("mode", mode ?? "-"));
                return null;
            }
            var runId = Str("runId");
            var node = Str("node");
            var step = Str("step");
            if (string.IsNullOrWhiteSpace(runId) || string.IsNullOrWhiteSpace(node) || step == null || !ClusterStepRules.AgentSteps.Contains(step))
            {
                error = Tx.Of("exec.refused_names", "refused: the job names no run, no node or no step the agent runs ({step})", ("step", step ?? "-"));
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
            error = Tx.Of("exec.refused_payload", "refused: the job's payload is not readable ({error})", ("error", ex.Message));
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
            result.SetReason(error ?? Tx.Of("exec.refused", "refused"));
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
            result.SetReason(LeftAsItIs(because != null ? Tx.Of("exec.cancelled_by_stop", "cancelled by the run's stop ({because})", ("because", because))
                : Tx.Of("exec.cancelled_agent_stops", "cancelled: the agent is stopping")));
            Log("warn", $"{tag}: {result.Reason}");
        }
        catch (Exception ex)
        {
            result.Result = StepResults.Failed;
            result.SetReason(LeftAsItIs(Tx.Of("exec.unexpected_error", "unexpected error: {error}", ("error", $"{ex.GetType().Name}: {ex.Message}"))));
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
        var deadline = _now() + TimeSpan.FromSeconds(r.TimeoutSeconds);
        if (before.Snapshot == null && r.Step == RunSteps.WaitHealthy && ClusterRunPlanner.Same(before.LocalName, r.Node))
        {
            // it waits for exactly this: a read that failed is "not healthy yet"
            WaitHealthy(r, result, tag, deadline, ct);
            Local(result, tag);
            return;
        }
        if (before.Snapshot == null)
        {
            Fail(StepResults.Refused, NothingDone(Tx.Of("report.not_read", "the cluster could not be read: {error}",
                ("error", before.Error ?? (object)Tx.Of("report.no_answer", "no answer")))));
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
        var failed = r.Step == RunSteps.WaitHealthy ? ClusterStepRules.NoWaitHelps(result.Checks, s, r.Node) : result.Checks.FirstOrDefault(c => c.Ok == false);
        if (failed != null)
        {
            // Windows still works on the storage: the server waits and asks again, as with the checks before the step
            result.Checks = ClusterStepRules.MarkStorageWaits(result.Checks, s);
            Fail(StepResults.Refused, NothingDone(ClusterRunPlanner.FailedCheck(failed)));
            return;
        }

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
                Fail(StepResults.Failed, Tx.Of("exec.restart_refused", "the restart was not initiated: {reason}", ("reason", refusal)));
                return;
            }
            result.Result = StepResults.Done;
            result.SetReason(Tx.Of("exec.restart_initiated", "restart initiated (in {seconds} s); the server waits for the node to come back", ("seconds", RestartGraceSeconds)));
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
            Fail(StepResults.Refused, NothingDone(Tx.Of("exec.drain_roles_not_read", "the roles on the node were not read (failback would not know what to move back)")));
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
        // C8-13: a step whose end state Windows reached by itself is not run again; one Windows is on its way to is
        // waited for without its command (no race with Windows)
        var already = ClusterStepRules.AlreadyThere(r.Step, s, r.Node);
        if (already != null)
        {
            result.Result = StepResults.Done;
            result.SetReason(already);
            result.SetDoneValue(already);
            result.After = result.Before;
            Log("info", $"{tag}: {already.En}");
            return;
        }
        var command = ClusterStepRules.Command(r.Step, s, r.Node, out var skip, r.Roles);
        if (command != null && ClusterStepRules.WindowsMoving(r.Step, s, r.Node))
        {
            Log("info", $"{tag}: Windows is changing the disks of {r.Node} by itself - the command is not run, the end state is waited for");
            command = null;
            skip = null;
        }
        else if (command == null)
        {
            result.Result = StepResults.Skipped;
            result.SetReason(skip ?? Tx.Of("exec.nothing_to_do", "nothing to do"));
            result.After = result.Before;
            return;
        }
        if (command != null)
        {
            result.Command = command;
            Log("info", $"{tag}: run [{command.Replace("\n", "; ")}]");
            var remaining = deadline - _now();
            ActionResult action;
            using (r.Step == RunSteps.Drain && ReadDrain is { } look && DrainProgress is { } tell
                       ? new DrainWatch(() => look(r.Node), tell, DrainInterval) : null)
                action = _actions.Run(command, remaining > TimeSpan.FromSeconds(10) ? remaining : TimeSpan.FromSeconds(10), ct);
            result.ExitCode = action.ExitCode;
            result.Output = string.IsNullOrWhiteSpace(action.Output) ? null : action.Output;
            result.Error = action.Error;
            Log(action.ExitCode == 0 ? "info" : "warn", $"{tag}: exit {action.ExitCode} in {action.DurationMs} ms" +
                (action.TimedOut ? " (time limit reached, stopped)" : "") +
                (result.Output != null ? $"; output: {result.Output.Replace("\n", " ")}" : "") +
                (action.Error != null ? $"; error output: {action.Error.Replace("\n", " ")}" : ""));
            // decided by the exit code and the time-limit flag, never by the (localized) error text
            // C8-13: a failed command while Windows itself moved the disks the same way (a race with Windows' own
            // maintenance on pause/resume) is not a failure: the end state decides - waited for below
            if (!action.TimedOut && action.ExitCode != 0 && action.ExitCode != ClusterActions.LanguageModeExit
                && (r.Step is RunSteps.MaintenanceOn or RunSteps.MaintenanceOff) && Read() is { Snapshot: { } again }
                && (ClusterStepRules.AlreadyThere(r.Step, again, r.Node) != null || ClusterStepRules.WindowsMoving(r.Step, again, r.Node)))
                Log("warn", $"{tag}: the command failed (exit {action.ExitCode}), but Windows is moving the disks of {r.Node} the same way by itself - the end state decides");
            else if (action.TimedOut || action.ExitCode != 0)
            {
                var why = action.TimedOut ? Tx.Of("exec.command_timeout", "the command did not finish within its time limit ({seconds} s) and was stopped",
                        ("seconds", (int)remaining.TotalSeconds))
                    : action.ExitCode == ClusterActions.LanguageModeExit
                        ? Tx.Of("exec.command_locked", "PowerShell is locked down on the node (not FullLanguage: Constrained Language Mode, AppLocker or WDAC) - the command did not run")
                    : Tx.Of("exec.command_failed", "the command failed (exit {code}): {error}", ("code", action.ExitCode), ("error", FirstLine(action.Error ?? action.Output)));
                Fail(StepResults.Failed, LeftAsItIs(why));
                After(r, result, tag);
                return;
            }
        }

        // 3. wait for the end state; the roles the step moves, with their state before
        var moved = r.Step switch
        {
            RunSteps.Drain => result.Drained,
            RunSteps.Rebalance => ClusterStepRules.RebalanceMoves(s, r.Node).Select(m => s.Roles.Items!.First(g => g.Name == m.Role))
                .Select(g => new DrainedRole(g.Name, g.Type ?? 0, g.IsCore, g.State)).ToList(),
            _ => r.Roles,
        };
        while (true)
        {
            ct.ThrowIfCancellationRequested();
            var now = Read();
            result.ReadMs += now.ReadMs;
            result.CpuMs += now.CpuMs;
            if (now.Snapshot != null)
            {
                var (done, value) = ClusterStepRules.Done(r.Step, now.Snapshot, r.Node, moved);
                result.SetDoneValue(value);
                Log(done ? "info" : "info", $"{tag}: end state {(done ? "reached" : "not yet")}: {value}");
                if (done)
                {
                    result.Result = StepResults.Done;
                    result.SetReason(value);
                    result.After = Summary(now.Snapshot, r.Node);
                    Log("info", $"{tag}: after - {Describe(result.After)}");
                    return;
                }
            }
            else
                Log("warn", $"{tag}: read failed while waiting: {now.Error}");
            if (_now() >= deadline)
            {
                Fail(StepResults.Failed, LeftAsItIs(Tx.Of("exec.end_state_timeout", "the end state was not reached within {seconds} s: {value}",
                    ("seconds", r.TimeoutSeconds), ("value", result.DoneValue != null ? result.DoneValueText() : ClusterRunPlanner.NotRead))));
                After(r, result, tag);
                return;
            }
            var pause = TimeSpan.FromSeconds(r.PollSeconds);
            var left = deadline - _now();
            _sleep(left < pause ? (left > TimeSpan.Zero ? left : TimeSpan.Zero) : pause, ct);
        }

        void Fail(string kind, Tx reason)
        {
            result.Result = kind;
            result.SetReason(reason);
        }
        void Log(string level, string line) => log(level, line);
    }

    /// <summary>wait_healthy: a read every ReadIntervalSeconds, each logged, until the cluster is healthy for HealthyReads
    /// reads in a row (none counted before MinWaitSeconds), a repair failed or is stuck (stop at once), or the time is up</summary>
    private void WaitHealthy(StepRequest r, StepResult result, string tag, DateTimeOffset deadline, CancellationToken ct)
    {
        var settings = r.HealthWait ?? new HealthWaitSettings();
        var watch = new ClusterHealthWatch(settings, _now(), r.Node);
        var reads = new List<Tx>();
        _log("info", $"{tag}: wait until the cluster is healthy - {settings.HealthyReads} healthy reads in a row, {settings.ReadIntervalSeconds} s apart, " +
            $"none before {settings.MinWaitSeconds} s; a repair stuck for {settings.StuckMinutes} min or failed stops at once; at most {r.TimeoutSeconds} s");
        while (true)
        {
            ct.ThrowIfCancellationRequested();
            var read = Read();
            result.ReadMs += read.ReadMs;
            result.CpuMs += read.CpuMs;
            var now = _now();
            if (result.Before == null && read.Snapshot is { } first)
            {
                // the first read failed: what the step checks before it waits is checked now
                result.Before = Summary(first, r.Node);
                result.Checks = ClusterStepRules.Preconditions(r.Step, first, r.Node, r.ClusterId, read.LocalName);
                if (ClusterStepRules.NoWaitHelps(result.Checks, first, r.Node) is { } never)
                {
                    result.Result = StepResults.Refused;
                    result.SetReason(NothingDone(ClusterRunPlanner.FailedCheck(never)));
                    return;
                }
            }
            var (state, value) = watch.Observe(read.Snapshot, now);
            var line = Tx.Of("health.read_line", "{time} {state}: {value}", ("time", now.UtcDateTime.ToString("HH:mm:ss", CultureInfo.InvariantCulture)),
                ("state", state switch { HealthState.Healthy => Tx.Of("health.state.healthy", "healthy"), HealthState.Failed => Tx.Of("health.state.failed", "FAILED"),
                    _ => Tx.Of("health.state.waiting", "waiting") }),
                ("value", read.Snapshot == null ? Tx.Of("health.read_failed", "read failed ({error})", ("error", read.Error)) : value));
            if (reads.Count < MaxLogLines)
            {
                reads.Add(line);
                result.SetReads(reads);
            }
            _log(state == HealthState.Failed ? "warn" : "info", $"{tag}: read - {line}");
            result.SetDoneValue(value);
            if (state == HealthState.Healthy)
            {
                result.Result = StepResults.Done;
                result.SetReason(value);
                result.After = Summary(read.Snapshot!, r.Node);
                return;
            }
            if (state == HealthState.Failed)
            {
                result.Result = StepResults.Failed;
                result.SetReason(Tx.Of("health.stops", "{value}; the run stops here, the node is left as it is", ("value", value)));
                if (read.Snapshot != null)
                    result.After = Summary(read.Snapshot, r.Node);
                return;
            }
            if (now >= deadline)
            {
                result.Result = StepResults.Failed;
                result.SetReason(LeftAsItIs(Tx.Of("health.timeout", "the cluster was not healthy within {minutes} min: {value}", ("minutes", r.TimeoutSeconds / 60), ("value", value))));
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
            result.PendingRollups = local.PendingRollups;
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
            result.SetReason(NothingDone(Updates == null ? Tx.Of("update_check.no_reader", "the update check cannot read Windows Update on this machine")
                : Tx.Of("update_check.no_request", "the job carries no update check (what was installed, the build before)")));
            return;
        }
        _log("info", string.Create(CultureInfo.InvariantCulture,
            $"{tag}: Windows Update scan (at most {r.UpdateCheck.ScanSeconds} s), build before {r.UpdateCheck.BuildBefore ?? "not read"}, installed by the run: {(r.UpdateCheck.Installed.Count == 0 ? "none" : string.Join(", ", r.UpdateCheck.Installed))}"));
        var state = Updates.Scan(TimeSpan.FromSeconds(r.UpdateCheck.ScanSeconds), ct);
        ct.ThrowIfCancellationRequested();
        result.Build = state.Build;
        result.RestartPending = state.RestartPending;
        var values = UpdateCheckRules.Values(r.UpdateCheck, state);
        result.SetUpdateValues(values);
        foreach (var value in values)
            _log("info", $"{tag}: {value}");
        var checks = UpdateCheckRules.Checks(r.UpdateCheck, state);
        result.Checks.AddRange(checks);
        foreach (var check in checks)
            _log(check.Ok == false ? "warn" : "info", $"{tag}: check {check.Id} = {check.Value} (expected {check.Expected}) -> " +
                (check.Ok switch { true => "ok", false => "FAILED", null => "info" }));
        var failed = checks.FirstOrDefault(c => c.Ok == false);
        result.SetDoneValue(Tx.Join("; ", values));
        if (failed != null)
        {
            result.Result = StepResults.Failed;
            result.SetReason(Tx.Of("update_check.failed", "{check}; the roles are not moved back, the node is left as it is", ("check", ClusterRunPlanner.FailedCheck(failed))));
            return;
        }
        result.Result = StepResults.Done;
        result.SetReason(r.UpdateCheck.Installed.Count == 0
            ? Tx.Of("update_check.done_nothing_installed", "no restart pending, nothing approved pending (build {build})", ("build", state.Build ?? "-"))
            : Tx.Of("update_check.done", "build {before} -> {after}, every installed update present, nothing approved pending, no restart pending",
                ("before", r.UpdateCheck.BuildBefore), ("after", state.Build)));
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
        Tx nodes = s.Nodes.Ok ? Tx.Join(", ", s.Nodes.Items!.Select(n => n.Drain is 1 or 3
            ? Tx.Of("summary.node_drain", "{node} {state} (drain {drain})", ("node", n.Name), ("state", n.StateName), ("drain", n.DrainName))
            : (Tx)$"{n.Name} {n.StateName}")) : ClusterRunPlanner.NotRead;
        var roles = s.Roles.Ok ? s.Roles.Items!.Where(g => !g.IsCore && ClusterRunPlanner.Same(g.OwnerNode, node)).Select(g => g.Name).ToList() : null;
        var own = s.Disks?.Ok == true ? s.Disks.Items!.FirstOrDefault(g => ClusterRunPlanner.Same(g.Name, node)) : null;
        Tx storage = s.S2d != true ? Tx.Of("summary.no_s2d", "no S2D")
            : Tx.Of("summary.storage", "virtual disks {disks}, storage jobs {jobs}, disks in maintenance {maintenance}",
                ("disks", s.VirtualDisks?.Ok == true ? Tx.Of("rule.virtual_disks.value", "{count} of {total} Healthy/OK",
                    ("count", s.VirtualDisks.Items!.Count(ClusterRunPlanner.VirtualDiskOk)), ("total", s.VirtualDisks.Items!.Count)) : ClusterRunPlanner.NotRead),
                ("jobs", s.Jobs?.Ok == true ? s.Jobs.Items!.Count : ClusterRunPlanner.NotRead),
                ("maintenance", s.Disks?.Ok == true ? s.Disks.Items!.Sum(g => g.Maintenance) : ClusterRunPlanner.NotRead));
        Tx listed = roles == null ? ClusterRunPlanner.NotRead : roles.Count == 0 ? ClusterRunPlanner.None
            : roles.Count > ClusterRunPlanner.MaxListed
                ? Tx.Of("summary.roles_more", "{roles} and {more} more", ("roles", string.Join(", ", roles.Take(ClusterRunPlanner.MaxListed))), ("more", roles.Count - ClusterRunPlanner.MaxListed))
                : string.Join(", ", roles);
        return StateSummary.Of(nodes, listed,
            s.S2d != true ? "-" : own == null ? Tx.Of("value.unknown", "unknown") : ClusterStepRules.InMaintenance(own.Maintenance, own.Total),
            storage, DateTimeOffset.UtcNow.UtcDateTime.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", CultureInfo.InvariantCulture));
    }

    /// <summary>"...; the node is left as it is" / "...; nothing was done" (a failed or refused step)</summary>
    private static Tx LeftAsItIs(Tx why) => Tx.Of("exec.left_as_it_is", "{why}; the node is left as it is", ("why", why));
    private static Tx NothingDone(Tx why) => Tx.Of("exec.nothing_done", "{why}; nothing was done", ("why", why));

    private static string Describe(StateSummary s) => $"nodes: {s.Nodes}; roles on the node: {s.RolesOnTarget}; its disks: {s.TargetDisks}; storage: {s.Storage}";

    private static string FirstLine(string? text) => (text ?? "").Split('\n').FirstOrDefault(l => l.Trim().Length > 0)?.Trim() ?? "-";
}
