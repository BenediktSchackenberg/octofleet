using System.Globalization;

namespace OctofleetAgent.Service.Cluster.Run;

/// <summary>
/// A cluster run's job result is sent again while the server does not take it (no connection, a timeout, 408, 429 or
/// a 5xx: a restart of the server, the live migration of its VM). The server keeps the run's state in its database and
/// moves its deadlines by its own outage; a result sent twice is harmless (the run only takes the result of the job it
/// waits for). A 4xx other than 408/429 is final: sent again it would be refused again.
/// </summary>
public static class ClusterResultRetry
{
    /// <summary>The pauses between the tries: about 17 minutes in all, then the result is given up (the run's own
    /// time limit then stops it; the node is left as it is)</summary>
    public static readonly TimeSpan[] Pauses =
        new[] { 5, 10, 20, 30, 60, 60, 120, 120, 300, 300 }.Select(s => TimeSpan.FromSeconds(s)).ToArray();

    /// <summary>Whether a try with this answer is tried again (null: no answer)</summary>
    public static bool Again(int? status) => status is null or 408 or 429 or >= 500;

    /// <summary>Sends until the server took it (true) or a final answer or the last try (false). send: the HTTP status,
    /// null when there was no answer.</summary>
    public static async Task<bool> SendAsync(Func<Task<int?>> send, Func<TimeSpan, CancellationToken, Task> pause,
        Action<string> log, CancellationToken ct)
    {
        for (var attempt = 0; ; attempt++)
        {
            var status = await send();
            if (status is >= 200 and < 300)
            {
                if (attempt > 0)
                    log($"result sent on try {attempt + 1}");
                return true;
            }
            if (!Again(status))
            {
                log($"result refused by the server ({status}): not sent again");
                return false;
            }
            if (attempt >= Pauses.Length || ct.IsCancellationRequested)
            {
                log(string.Create(CultureInfo.InvariantCulture, $"result not sent after {attempt + 1} tries ({(status == null ? "no answer" : status.Value.ToString(CultureInfo.InvariantCulture))}): given up"));
                return false;
            }
            log(string.Create(CultureInfo.InvariantCulture, $"result not sent ({(status == null ? "no answer" : status.Value.ToString(CultureInfo.InvariantCulture))}): try {attempt + 2} in {Pauses[attempt].TotalSeconds:0} s"));
            try
            {
                await pause(Pauses[attempt], ct);
            }
            catch (OperationCanceledException)
            {
                log("result not sent: the service stops");
                return false;
            }
        }
    }
}
