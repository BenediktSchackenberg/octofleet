using OctofleetAgent.Service.Cluster.Steps;

namespace OctofleetAgent.ClusterSteps.Tests;

/// <summary>A node's update state as the update check reads it (invented KB IDs and builds)</summary>
public sealed class FakeUpdates : IUpdateStateReader
{
    public UpdateState State = new();
    public int Scans;
    public TimeSpan LastLimit;

    public UpdateState ReadLocal() => new() { Build = State.Build, RestartPending = State.RestartPending, RestartReasons = State.RestartReasons, PendingRollups = State.PendingRollups, Source = State.Source };

    public UpdateState Scan(TimeSpan limit, CancellationToken ct)
    {
        Scans++;
        LastLimit = limit;
        ct.ThrowIfCancellationRequested();
        return State;
    }
}
