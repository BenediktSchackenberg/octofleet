namespace OctofleetAgent.Service;

/// <summary>
/// How a Windows Update search with a time limit ended: it finished, its time limit ran out (the COM call cannot be
/// cancelled and ends in the background), or the agent is stopping (the service stops, e.g. for an agent update).
/// A stop is not a failed search: "did not finish within 20 min" only when the 20 minutes really passed.
/// </summary>
public static class UpdateSearchWait
{
    public enum Ending { Finished, TimedOut, Stopping }

    /// <summary>Waits for the search, at most <paramref name="limit"/>; a cancelled token is a stop, not a time-out</summary>
    public static async Task<Ending> WaitAsync(Task search, TimeSpan limit, CancellationToken ct)
    {
        using var timer = CancellationTokenSource.CreateLinkedTokenSource(ct);
        var delay = Task.Delay(limit, timer.Token);
        var first = await Task.WhenAny(search, delay);
        timer.Cancel();   // the delay ends with the wait
        if (first == search)
            return Ending.Finished;
        return ct.IsCancellationRequested ? Ending.Stopping : Ending.TimedOut;
    }

    public static string TimedOutError(TimeSpan limit) => $"Windows Update search did not finish within {limit.TotalMinutes:0} min";

    public const string AgentStopping = "the agent is stopping";

    public static string StoppingMessage(double seconds, string because = AgentStopping) =>
        $"Windows Update search cancelled after {seconds.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture)} s: {because}";
}
