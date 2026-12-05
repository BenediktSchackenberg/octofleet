using Microsoft.Extensions.Logging;

namespace OctofleetAgent.Service;

/// <summary>What became of one upload of the update search result.</summary>
public enum ScanUploadResult
{
    /// <summary>The server took it.</summary>
    Sent,
    /// <summary>The server refused it (4xx) or the agent failed to build it - another try would not help.</summary>
    Rejected,
    /// <summary>Not reachable, timed out or 5xx after every attempt - the next search reports again.</summary>
    Failed,
    /// <summary>The agent is stopping (service stop, self-update, shutdown) - the search after the
    /// next start (2 minutes after it) reports again.</summary>
    Interrupted,
}

/// <summary>
/// Sends the update search result (POST /api/v1/patches/scan-results) and tells the agent stopping
/// from a real problem. A stop cancels <c>stopping</c> while the request is under way; that is no
/// error: one information line, nothing retried, the stop is not delayed. A timeout or a connection
/// problem is a warning and is tried again after <c>retryDelays</c> (1, 5, 15 minutes by default),
/// each wait ending at once when the agent stops.
/// </summary>
public static class ScanResultUpload
{
    public static readonly TimeSpan[] DefaultRetryDelays =
        { TimeSpan.FromMinutes(1), TimeSpan.FromMinutes(5), TimeSpan.FromMinutes(15) };

    /// <param name="send">Builds and sends a new request each time (a request can be sent once).</param>
    /// <param name="delay">Waits between attempts (Task.Delay; replaced in tests).</param>
    public static async Task<ScanUploadResult> SendAsync(
        Func<CancellationToken, Task<HttpResponseMessage>> send, ILogger logger, CancellationToken stopping,
        IReadOnlyList<TimeSpan>? retryDelays = null, Func<TimeSpan, CancellationToken, Task>? delay = null)
    {
        retryDelays ??= DefaultRetryDelays;
        delay ??= Task.Delay;
        for (var attempt = 0; ; attempt++)
        {
            string reason;
            try
            {
                using var response = await send(stopping);
                using var request = response.RequestMessage; // HttpClient sets it; disposes its content
                if (response.IsSuccessStatusCode) return ScanUploadResult.Sent;
                var body = await ReadBodyAsync(response, stopping);
                if (!AgentHttp.IsRetryable(response.StatusCode))
                {
                    logger.LogWarning("Failed to report patches: {Status} - {Body}", response.StatusCode, body);
                    return ScanUploadResult.Rejected;
                }
                reason = $"{(int)response.StatusCode} {response.StatusCode}";
            }
            catch (OperationCanceledException) when (stopping.IsCancellationRequested)
            {
                return Interrupted(logger);
            }
            catch (Exception ex) when (AgentHttp.IsTransient(ex, stopping))
            {
                reason = AgentHttp.Reason(ex);
            }
            catch (Exception ex)
            {
                logger.LogError(ex, "Failed to report scan results");
                return ScanUploadResult.Rejected;
            }

            if (attempt >= retryDelays.Count)
            {
                logger.LogWarning("Reporting the update search failed: {Reason} - gave up after {Attempts} attempts; the next search reports again",
                    reason, attempt + 1);
                return ScanUploadResult.Failed;
            }
            var wait = retryDelays[attempt];
            logger.LogWarning("Reporting the update search failed: {Reason} - trying again in {Minutes:0.#} min (attempt {Attempt} of {Attempts})",
                reason, wait.TotalMinutes, attempt + 1, retryDelays.Count + 1);
            try
            {
                await delay(wait, stopping);
            }
            catch (OperationCanceledException) when (stopping.IsCancellationRequested)
            {
                return Interrupted(logger);
            }
        }
    }

    private static ScanUploadResult Interrupted(ILogger logger)
    {
        logger.LogInformation("Scan upload interrupted by shutdown; the next scan reports again (2 minutes after the agent starts)");
        return ScanUploadResult.Interrupted;
    }

    private static async Task<string> ReadBodyAsync(HttpResponseMessage response, CancellationToken stopping)
    {
        try { return await response.Content.ReadAsStringAsync(stopping); }
        catch (Exception ex) when (ex is not OperationCanceledException) { return ""; }
    }
}
