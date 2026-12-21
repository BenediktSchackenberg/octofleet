namespace OctofleetAgent.Service.AdDiscovery;

/// <summary>
/// The AD discovery service's loop: one round, then wait. A round that fails for any reason - also a timeout of the
/// HTTP client, which .NET reports as TaskCanceledException, an OperationCanceledException - is logged and the loop
/// goes on. Only the agent stopping ends it. An exception that left ExecuteAsync would stop the whole agent:
/// .NET's default BackgroundServiceExceptionBehavior.StopHost ends the host cleanly (exit 0), so the service's
/// recovery actions never restart it.
/// </summary>
public static class AdDiscoveryLoop
{
    public static readonly TimeSpan AfterFailure = TimeSpan.FromMinutes(15);

    /// <summary>Runs until <paramref name="stopping"/> is cancelled; returns then, never throws</summary>
    public static async Task RunAsync(Func<CancellationToken, Task<TimeSpan>> round,
        Func<TimeSpan, CancellationToken, Task> wait, Action<Exception> failed, CancellationToken stopping)
    {
        while (!stopping.IsCancellationRequested)
        {
            var next = AfterFailure;
            try
            {
                next = await round(stopping);
            }
            catch (Exception ex) when (!stopping.IsCancellationRequested)
            {
                failed(ex);
            }
            catch (OperationCanceledException)
            {
                return; // the agent stops
            }
            try
            {
                await wait(next, stopping);
            }
            catch (OperationCanceledException) when (stopping.IsCancellationRequested)
            {
                return;
            }
        }
    }
}
