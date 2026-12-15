namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// Whether the agent was not running for a while (the PC asleep, hibernated, or off with fast startup): the loops
/// that run anyway (the job poll, the restart coordinator) call <see cref="Touch"/>; a gap of more than
/// <see cref="GapAfter"/> between two calls is kept as the last absence. The restart coordinator asks for it when it
/// wakes after a restart time it missed (DeadlinePlanner.AfterReturn: away at the deadline for long, or only briefly).
/// No timer of its own. Pure, tested off Windows.
/// </summary>
public static class AgentHeartbeat
{
    /// <summary>The job poll runs at least every 15 minutes while the agent runs (its longest back-off without a
    /// network); a longer silence is an absence</summary>
    public static readonly TimeSpan GapAfter = TimeSpan.FromMinutes(20);

    private static readonly object Gate = new();
    private static DateTimeOffset? _last;
    private static (DateTimeOffset From, DateTimeOffset To)? _gap;

    public static void Touch(DateTimeOffset now)
    {
        lock (Gate)
        {
            if (_last is { } last && now - last > GapAfter)
                _gap = (last, now);
            if (_last == null || now > _last)
                _last = now;
        }
    }

    /// <summary>The last time the agent ran before an absence that covers <paramref name="at"/>; null when it ran then
    /// (or nothing is known)</summary>
    public static DateTimeOffset? OfflineSince(DateTimeOffset at)
    {
        lock (Gate)
        {
            return _gap is { } g && g.From <= at && g.To >= at ? g.From : null;
        }
    }

    /// <summary>For the tests: forget everything</summary>
    public static void Reset()
    {
        lock (Gate)
        {
            _last = null;
            _gap = null;
        }
    }
}
