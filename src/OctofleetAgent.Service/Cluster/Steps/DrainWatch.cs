using System.Text.Json;

namespace OctofleetAgent.Service.Cluster.Steps;

/// <summary>What is still on the node while it is drained: the roles left there and the resources Windows is taking offline or
/// online right now</summary>
public sealed record DrainState(IReadOnlyList<DrainRole> Roles, IReadOnlyList<DrainResource> Resources)
{
    public const int MaxItems = 20;

    public DrainState Capped() => new(Roles.Take(MaxItems).ToList(), Resources.Take(MaxItems).ToList());
}

public sealed record DrainRole(string Name, int Type);

/// <param name="State">MSCluster_Resource.State: 128 pending, 129 online pending, 130 offline pending</param>
public sealed record DrainResource(string Name, string? Type, string? Role, int State);

/// <summary>
/// Looks at the node every few seconds while Windows drains it, and tells the server when something changed (else once a
/// minute). Two small queries of the local cluster WMI provider, nothing else; it ends with the drain and can never fail it.
/// </summary>
public sealed class DrainWatch : IDisposable
{
    public static readonly TimeSpan Interval = TimeSpan.FromSeconds(10);
    public static readonly TimeSpan Repeat = TimeSpan.FromSeconds(60);
    private readonly CancellationTokenSource _stop = new();
    private readonly Task _work;

    /// <param name="read">null: not read this time</param>
    /// <param name="send">false: the server does not take it (an older server) - the watch ends</param>
    public DrainWatch(Func<DrainState?> read, Func<DrainState, bool> send, TimeSpan? interval = null, TimeSpan? repeat = null)
    {
        var (pause, again) = (interval ?? Interval, repeat ?? Repeat);
        _work = Task.Run(() =>
        {
            string? last = null;
            var sent = System.Diagnostics.Stopwatch.StartNew();
            while (!_stop.Token.WaitHandle.WaitOne(pause))
            {
                try
                {
                    if (read() is not { } state)
                        continue;
                    state = state.Capped();
                    var now = JsonSerializer.Serialize(state);
                    if (now == last && sent.Elapsed < again)
                        continue;
                    if (_stop.IsCancellationRequested || !send(state))
                        return;
                    last = now;
                    sent.Restart();
                }
                catch (Exception)
                {
                    // only shown while waiting: tried again at the next look
                }
            }
        });
    }

    public void Dispose()
    {
        _stop.Cancel();
        _work.Wait(TimeSpan.FromSeconds(15));
    }
}
