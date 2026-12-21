using System.Text.Json;

namespace OctofleetAgent.Service;

/// <summary>Wake-ups from the server's long-poll (GET /api/v1/agent/wait, #283) to the agent's polls.
///
/// The <see cref="AgentWaiter"/> keeps one request open; when the server answers with kinds of work
/// ("jobs", "live", ...), it wakes the polls of those kinds here. A poll waits with
/// <see cref="WaitAsync"/> instead of a fixed delay: it runs at once on a wake-up, else after its interval.
/// While the long-poll works (<see cref="Active"/>), idle polls stretch their interval to
/// <see cref="IdleInterval"/> - the server wakes them when there is work. Without it (an older server)
/// every poll keeps its own interval, as before. No Windows API here, so it can be tested anywhere.</summary>
public static class AgentWake
{
    /// <summary>The kinds this agent asks for; the server ignores kinds it does not know</summary>
    public static readonly string[] Kinds = { "jobs", "remediation", "terminal", "screen", "shell", "deployments", "live", "ad-discovery" };

    /// <summary>How long an idle poll waits while the long-poll works: a safety net only</summary>
    public static readonly TimeSpan IdleInterval = TimeSpan.FromMinutes(5);

    private static readonly object Gate = new();
    private static readonly Dictionary<string, TaskCompletionSource> Signals = new();
    private static readonly HashSet<string> Pending = new();
    private static volatile bool _active;

    /// <summary>The long-poll answered normally recently: polls may idle longer</summary>
    public static bool Active
    {
        get => _active;
        set => _active = value;
    }

    /// <summary>The wait of a poll: its own interval, or <see cref="IdleInterval"/> while the long-poll
    /// works (never shorter than its own)</summary>
    public static TimeSpan Idle(TimeSpan normal) => Active && IdleInterval > normal ? IdleInterval : normal;

    /// <summary>Wakes the polls of these kinds; a wake-up for a poll that is not waiting is kept until it waits</summary>
    public static void Wake(IEnumerable<string> kinds)
    {
        lock (Gate)
        {
            foreach (var kind in kinds)
            {
                if (Signals.Remove(kind, out var signal))
                    signal.TrySetResult();
                else
                    Pending.Add(kind);
            }
        }
    }

    /// <summary>Waits until a wake-up of the kind or the delay is over; true when woken</summary>
    public static async Task<bool> WaitAsync(string kind, TimeSpan delay, CancellationToken ct)
    {
        TaskCompletionSource signal;
        lock (Gate)
        {
            if (Pending.Remove(kind)) return true;
            if (!Signals.TryGetValue(kind, out signal!))
            {
                signal = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
                Signals[kind] = signal;
            }
        }
        var timeout = Task.Delay(delay, ct);
        var first = await Task.WhenAny(signal.Task, timeout).ConfigureAwait(false);
        ct.ThrowIfCancellationRequested();
        if (first == signal.Task) return true;
        lock (Gate)
        {
            if (Signals.TryGetValue(kind, out var current) && current == signal) Signals.Remove(kind);
        }
        return false;
    }

    /// <summary>The kinds of a long-poll answer ({"wake": ["jobs", ...]}); null when it is not one
    /// (an older server, a proxy page)</summary>
    public static string[]? ParseAnswer(string body)
    {
        try
        {
            using var doc = JsonDocument.Parse(body);
            if (doc.RootElement.ValueKind != JsonValueKind.Object
                || !doc.RootElement.TryGetProperty("wake", out var wake) || wake.ValueKind != JsonValueKind.Array)
                return null;
            return wake.EnumerateArray().Where(k => k.ValueKind == JsonValueKind.String).Select(k => k.GetString()!).ToArray();
        }
        catch (JsonException)
        {
            return null;
        }
    }

    /// <summary>For tests: forget all waits and wake-ups</summary>
    public static void Reset()
    {
        lock (Gate)
        {
            Signals.Clear();
            Pending.Clear();
            _active = false;
        }
    }
}
