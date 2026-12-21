namespace OctofleetAgent.Service;

/// <summary>
/// Watches the agent's background loops. A loop that ends with an exception while the agent is not stopping - also
/// an OperationCanceledException such as the HTTP client's timeout (TaskCanceledException) - is reported to
/// <c>faulted</c>. A loop that ends normally, or with any exception after the agent began to stop, is not.
/// </summary>
public static class AgentLoopWatch
{
    public static Task WatchAsync(IEnumerable<(string Name, Task Loop)> loops, CancellationToken stopping,
        Action<string, Exception> faulted) =>
        Task.WhenAll(loops.Select(async loop =>
        {
            try
            {
                await loop.Loop.ConfigureAwait(false);
            }
            catch (Exception ex) when (!stopping.IsCancellationRequested)
            {
                faulted(loop.Name, ex);
            }
            catch
            {
                // the agent is stopping: the loop's end is expected
            }
        }));
}
