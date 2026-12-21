using OctofleetAgent.Service.Cluster.Run;

namespace OctofleetAgent.Service.Cluster.Steps;

/// <summary>
/// The cluster step that runs in the background on this node (wait_healthy, update_check: they only read and wait, up to
/// an hour). Meanwhile the job poller stays live:
/// - read-only jobs (inventory, a Windows Update scan, a pretend check) run at once;
/// - the run's stop reaches the step within one poll: a `cluster_cancel` job for its run cancels it;
/// - jobs that change the node (install, restart, scripts, PowerShell, the agent's own restart) are held - they run
///   after the step ended ("node is in a cluster run"). The server holds them too; this is the agent's own guard.
/// One background step at a time: a second one is refused (the server never sends one).
/// </summary>
public sealed class ClusterBackgroundStep
{
    public const string CancelCommandType = "cluster_cancel";

    /// <summary>The job types that change the node: held while a step runs in the background</summary>
    public static readonly string[] Changing =
    {
        "run", "script", "powershell", "install_package", "uninstall_package", "update_package", "patch_install",
        "restart-agent", "uninstall-agent", "service_reconcile", "reboot", ClusterStepExecutor.CommandType,
    };

    private readonly object _gate = new();
    private Active? _active;

    private sealed class Active
    {
        public required string RunId { get; init; }
        public required string Node { get; init; }
        public required string Step { get; init; }
        public required string InstanceId { get; init; }
        public required CancellationTokenSource Cancel { get; init; }
        public required DateTimeOffset Since { get; init; }
        public string? CancelReason { get; set; }
        public Task? Work { get; set; }
    }

    /// <summary>Whether a `cluster_step` job runs in the background (its payload's step is wait_healthy or update_check)</summary>
    public static bool RunsInBackground(string? payload)
    {
        if (string.IsNullOrWhiteSpace(payload))
            return false;
        try
        {
            using var doc = System.Text.Json.JsonDocument.Parse(payload);
            return doc.RootElement.ValueKind == System.Text.Json.JsonValueKind.Object
                   && doc.RootElement.TryGetProperty("step", out var step) && step.ValueKind == System.Text.Json.JsonValueKind.String
                   && ClusterStepRules.Background.Contains(step.GetString());
        }
        catch (System.Text.Json.JsonException)
        {
            return false;   // not readable: the step runner refuses it the usual way
        }
    }

    /// <summary>The run id a payload names (cluster_step, cluster_cancel); null when not readable</summary>
    public static string? RunIdOf(string? payload)
    {
        if (string.IsNullOrWhiteSpace(payload))
            return null;
        try
        {
            using var doc = System.Text.Json.JsonDocument.Parse(payload);
            return doc.RootElement.ValueKind == System.Text.Json.JsonValueKind.Object
                   && doc.RootElement.TryGetProperty("runId", out var id) && id.ValueKind == System.Text.Json.JsonValueKind.String
                ? id.GetString() : null;
        }
        catch (System.Text.Json.JsonException)
        {
            return null;
        }
    }

    /// <summary>What runs now ("run X: wait_healthy of NODE since 09:00:00Z"), null when nothing</summary>
    public string? Busy
    {
        get
        {
            lock (_gate)
                return _active == null ? null
                    : $"run {_active.RunId}: {_active.Step} of {_active.Node} since {_active.Since.UtcDateTime.ToString("HH:mm:ss'Z'", System.Globalization.CultureInfo.InvariantCulture)}";
        }
    }

    /// <summary>Whether a job of this type waits until the background step ended</summary>
    public bool Holds(string? commandType) => Busy != null && Changing.Contains(commandType ?? "run");

    /// <summary>Starts the step's work in the background. False (with what runs) when one runs already. The work gets a
    /// token that a cancel for its run, or the agent stopping, cancels; it must never throw (the step runner does not).</summary>
    public bool TryStart(string runId, string node, string step, string instanceId, DateTimeOffset now, CancellationToken stopping,
        Func<CancellationToken, Task> work, out string? busy)
    {
        Active active;
        lock (_gate)
        {
            if (_active != null)
            {
                busy = $"run {_active.RunId}: {_active.Step} of {_active.Node}";
                return false;
            }
            active = new Active
            {
                RunId = runId, Node = node, Step = step, InstanceId = instanceId, Since = now,
                Cancel = CancellationTokenSource.CreateLinkedTokenSource(stopping),
            };
            _active = active;
            // started inside the lock: its end (below) waits for it, so Current always sees the task
            // R3-2: the self-update holds while the step waits here (registered before the lock is left)
            var hold = SelfUpdateHold.Step();
            active.Work = Task.Run(async () =>
            {
                try
                {
                    await work(active.Cancel.Token);
                }
                finally
                {
                    hold.Dispose();
                    lock (_gate)
                    {
                        if (ReferenceEquals(_active, active))
                            _active = null;
                        active.Cancel.Dispose();
                    }
                }
            }, CancellationToken.None);
        }
        busy = null;
        return true;
    }

    /// <summary>A stop of the run: cancels its background step. (true, what was cancelled) - or (false, why not: nothing
    /// runs, or a step of another run)</summary>
    public (bool Cancelled, string Message) Cancel(string? runId, string reason)
    {
        lock (_gate)
        {
            if (_active == null)
                return (false, "no cluster step runs in the background (it ended already)");
            if (runId == null || !string.Equals(_active.RunId, runId, StringComparison.OrdinalIgnoreCase))
                return (false, $"the step in the background belongs to run {_active.RunId}, not {runId ?? "-"}: not cancelled");
            _active.CancelReason = reason;
            try
            {
                _active.Cancel.Cancel();
            }
            catch (ObjectDisposedException)
            {
                return (false, "the step ended meanwhile");
            }
            return (true, $"{_active.Step} of {_active.Node} cancelled: {reason}");
        }
    }

    /// <summary>Why the running step's token was cancelled (the run's stop), null: not by a cancel (the agent stops)</summary>
    public string? CancelReason(string runId)
    {
        lock (_gate)
            return _active != null && string.Equals(_active.RunId, runId, StringComparison.OrdinalIgnoreCase) ? _active.CancelReason : null;
    }

    /// <summary>The running step's task (tests, the agent's stop); a finished task when nothing runs</summary>
    public Task Current
    {
        get
        {
            lock (_gate)
                return _active?.Work ?? Task.CompletedTask;
        }
    }
}
