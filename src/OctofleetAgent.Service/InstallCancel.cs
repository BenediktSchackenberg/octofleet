using System.Text.Json;

namespace OctofleetAgent.Service;

/// <summary>
/// The cancel of a running patch_install job (the server's job_cancel): before each Windows Update step - the
/// download, each installation call, the Microsoft Update pass of a job with both lists - the agent asks the server
/// (<c>GET /api/v1/jobs/instances/{id}/state</c>) whether the job's cancel was requested. When it was, the agent
/// starts no further step: the updates not handed to Windows yet are reported as <see cref="Outcome"/> and the job as
/// cancelled, with what it installed. The step Windows is in always finishes - Windows Update is never interrupted and
/// no servicing process is stopped (that can corrupt the component store). No answer (server away, an older server
/// without the route): the installation goes on, as before. Once seen, a cancel stays seen.
/// </summary>
public sealed class InstallCancel
{
    /// <summary>The outcome of an update the job did not install because it was cancelled</summary>
    public const string Outcome = "cancelled";
    public const string Reason = "not installed: the job was cancelled before this update (the agent stops between Windows Update steps, never during one)";
    /// <summary>The restart note of a cancelled job whose installed updates need a restart: the job's restart choice is not applied</summary>
    public const string RestartNotDone = "restart needed - not done: the installation was cancelled";

    private readonly Func<bool?> _ask;
    private readonly Action<string>? _log;
    private int _requested;

    /// <param name="ask">Asks the server: true when the cancel was requested, false when not, null without an answer</param>
    public InstallCancel(Func<bool?> ask, Action<string>? log = null)
    {
        _ask = ask;
        _log = log;
    }

    /// <summary>Never cancelled (a job without a run ID, tests)</summary>
    public static InstallCancel Never() => new(() => false);

    /// <summary>A step was skipped because the cancel was requested</summary>
    public bool Requested => Volatile.Read(ref _requested) == 1;

    /// <summary>Before a step: true when the job's cancel was requested (now or before) - then the step does not start</summary>
    public bool StopBefore(string step)
    {
        if (Requested) return true;
        bool? answer;
        try { answer = _ask(); }
        catch (Exception ex) { answer = null; _log?.Invoke($"Whether the job was cancelled was not read before {step}: {ex.Message}"); }
        if (answer == true)
        {
            Interlocked.Exchange(ref _requested, 1);
            _log?.Invoke($"The job's cancel was requested: {step} does not start; nothing more of this job is installed");
            return true;
        }
        if (answer == null) _log?.Invoke($"Whether the job was cancelled was not read before {step}: going on");
        return false;
    }

    /// <summary>
    /// Runs the batches in order and asks before each; returns the items of the batches that did not run (cancelled).
    /// A batch that started always runs to its end.
    /// </summary>
    public List<T> RunBatches<T>(IReadOnlyList<IReadOnlyList<T>> batches, Action<IReadOnlyList<T>> install, Func<IReadOnlyList<T>, string> step)
    {
        for (int b = 0; b < batches.Count; b++)
        {
            if (StopBefore(step(batches[b])))
                return batches.Skip(b).SelectMany(x => x).ToList();
            install(batches[b]);
        }
        return new List<T>();
    }

    /// <summary>The server's answer: <c>{"cancelRequested": true}</c>; null when it is not readable</summary>
    public static bool? ParseAnswer(string? body)
    {
        if (string.IsNullOrWhiteSpace(body)) return null;
        try
        {
            using var doc = JsonDocument.Parse(body);
            if (doc.RootElement.ValueKind != JsonValueKind.Object
                || !doc.RootElement.TryGetProperty("cancelRequested", out var value)) return null;
            return value.ValueKind switch { JsonValueKind.True => true, JsonValueKind.False => false, _ => null };
        }
        catch (JsonException)
        {
            return null;
        }
    }

    /// <summary>These updates were not installed: the job was cancelled before them</summary>
    public static void MarkCancelled(PatchInstallResult result, IEnumerable<string> keys)
    {
        foreach (var key in keys)
        {
            result.Outcomes[key] = new PatchOutcome(Outcome);
            result.Reasons[key] = Reason;
            result.Cancelled = true;
        }
    }
}
