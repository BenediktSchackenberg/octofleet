using System.Globalization;

namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// R3-2 (decided 2026-12-19): the agent does not update itself on a failover cluster node while a cluster run of its
/// cluster is active - its waiting phases included - and not when it cannot ask: after its own restart (no answer yet),
/// while the server is not reachable (the last answer older than <see cref="MaxAnswerAge"/>), or when the server does not
/// say. The answer comes with every job poll (`clusterRun` of GET /api/v1/jobs/pending/{node}); a cluster step or check
/// running on this node holds it too. A machine that is known not to be a cluster node updates as before.
/// Pure decision (<see cref="Decide(ClusterState?, DateTime?, bool?, string?, int, DateTime)"/>), tested off Windows.
/// </summary>
public static class SelfUpdateHold
{
    /// <summary>How old the server's last answer may be (the job poll asks at least every 5 minutes)</summary>
    public static readonly TimeSpan MaxAnswerAge = TimeSpan.FromMinutes(10);

    private static readonly object Gate = new();
    private static DateTime? _answeredAt;
    private static bool? _active;
    private static string? _runId;
    private static int _localSteps;

    /// <summary>The server's answer of a job poll that succeeded: active true/false, null when it did not say</summary>
    public static void Answer(bool? active, string? runId, DateTime utcNow)
    {
        lock (Gate)
        {
            _answeredAt = utcNow;
            _active = active;
            _runId = runId;
        }
    }

    /// <summary>A cluster run's job on this node (a check, a step, a background wait): held until it is disposed</summary>
    public static IDisposable Step()
    {
        Interlocked.Increment(ref _localSteps);
        return new Release();
    }

    private sealed class Release : IDisposable
    {
        private int _done;

        public void Dispose()
        {
            if (Interlocked.Exchange(ref _done, 1) == 0)
                Interlocked.Decrement(ref _localSteps);
        }
    }

    /// <summary>Whether the agent may update itself now (reads the cluster membership's last value)</summary>
    public static (bool Allowed, string Reason) Decide(ClusterMembership? membership, DateTime utcNow)
    {
        lock (Gate)
            return Decide(membership?.State, _answeredAt, _active, _runId, Volatile.Read(ref _localSteps), utcNow);
    }

    public static (bool Allowed, string Reason) Decide(ClusterState? state, DateTime? answeredAt, bool? active, string? runId,
        int localSteps, DateTime utcNow)
    {
        if (localSteps > 0)
            return (false, "a cluster run's step or check runs on this node");
        if (state == ClusterState.None)
            return (true, "not a failover cluster node");
        var what = state == ClusterState.Member ? "a failover cluster node" : "maybe a failover cluster node (membership not known)";
        if (answeredAt is not { } at)
            return (false, $"{what}: no answer from the Octofleet server since the agent started - whether a cluster run is active is not known");
        var age = utcNow - at;
        if (age > MaxAnswerAge)
            return (false, string.Create(CultureInfo.InvariantCulture,
                $"{what}: the server's last answer is {age.TotalMinutes:0} min old (more than {MaxAnswerAge.TotalMinutes:0}) - whether a cluster run is active is not known"));
        return active switch
        {
            true => (false, $"{what}: cluster run {runId ?? "-"} is active"),
            false => (true, $"{what}: no cluster run is active (the server's answer {age.TotalSeconds.ToString("0", CultureInfo.InvariantCulture)} s ago)"),
            null => (false, $"{what}: the server did not say whether a cluster run is active"),
        };
    }

    /// <summary>For tests: forget every answer and step</summary>
    public static void Reset()
    {
        lock (Gate)
        {
            _answeredAt = null;
            _active = null;
            _runId = null;
        }
        Interlocked.Exchange(ref _localSteps, 0);
    }
}
