using System.Diagnostics;
using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace OctofleetAgent.Service.Cluster.Events;

/// <summary>What the server asks for (backend/cluster_run_watch.py): the run, which events (`set`) and since when. The server
/// names a set, never a log or a query.</summary>
public sealed record ClusterEventRequest(string RunId, string? Node, string Set, DateTimeOffset Since, DateTimeOffset? Until)
{
    /// <summary>The cluster lost its quorum or a node, or the cluster service ended (System log)</summary>
    public const string Cluster = "cluster";
    /// <summary>Errors and warnings of the Hyper-V logs: why a virtual machine did not move</summary>
    public const string Moves = "moves";
    /// <summary>Never further back than this, whatever the server asks</summary>
    public static readonly TimeSpan MaxAge = TimeSpan.FromDays(2);

    public static ClusterEventRequest? Parse(string? payload, DateTimeOffset now, out string? error)
    {
        error = null;
        try
        {
            using var doc = JsonDocument.Parse(payload ?? "");
            var root = doc.RootElement;
            string? Text(string name) => root.ValueKind == JsonValueKind.Object && root.TryGetProperty(name, out var v)
                && v.ValueKind == JsonValueKind.String ? v.GetString() : null;
            DateTimeOffset? Time(string name) => DateTimeOffset.TryParse(Text(name), CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal, out var t) ? t.ToUniversalTime() : null;
            var (runId, set, since) = (Text("runId"), Text("set"), Time("since"));
            if (string.IsNullOrWhiteSpace(runId) || set is not (Cluster or Moves) || since == null)
            {
                error = "the job names no run, no known set of events or no start time";
                return null;
            }
            return new ClusterEventRequest(runId, Text("node"), set, since.Value < now - MaxAge ? now - MaxAge : since.Value, Time("until"));
        }
        catch (JsonException ex)
        {
            error = $"the payload is not readable: {ex.Message}";
            return null;
        }
    }
}

/// <summary>One event as Windows wrote it. Text: in the node's own language. About: the node an event names (1135).</summary>
public sealed record ClusterEvent(long? RecordId, DateTimeOffset Time, int Id, int Level, string Provider, string Log, string Text, string? About = null);

/// <param name="Error">why the log was not read; null: read</param>
/// <param name="Absent">the log does not exist on this node (no Hyper-V role): nothing to read, no error</param>
public sealed record ClusterEventLog(string Log, int Count, string? Error, bool Absent = false);

public sealed class ClusterEventReport
{
    public string Kind { get; set; } = "cluster_events_result";
    public string RunId { get; set; } = "";
    public string? Set { get; set; }
    public string Node { get; set; } = "";
    public string? AgentVersion { get; set; }
    public DateTimeOffset ReadAt { get; set; }
    public DateTimeOffset? Since { get; set; }
    public List<ClusterEvent> Events { get; set; } = new();
    public List<ClusterEventLog> Logs { get; set; } = new();
    /// <summary>More events than the caps let through: the newest are kept</summary>
    public bool Truncated { get; set; }
    public string? Error { get; set; }
    public long Ms { get; set; }
}

/// <summary>One log to read: its name and the XPath of its events (without the time)</summary>
public sealed record ClusterEventQuery(string Log, string Filter);

public interface IClusterEventSource
{
    /// <summary>The events of the query since then, newest first, at most `max`. Throws ClusterEventLogAbsent when the log
    /// does not exist, any other exception when it was not read.</summary>
    /// <summary>At most <paramref name="max"/> events, the newest first. <paramref name="counts"/> (event ID, provider, first value): an event
    /// it refuses is no answer and takes no place in that number</summary>
    IEnumerable<ClusterEvent> Read(ClusterEventQuery query, DateTimeOffset since, DateTimeOffset? until, Func<int, string, string?, bool> counts, int max, CancellationToken ct);

    /// <summary>The names Windows uses for the cluster service in its texts (7031 carries the display name, which is localized)</summary>
    IReadOnlyCollection<string> ClusterServiceNames();
}

public sealed class ClusterEventLogAbsent : Exception
{
    public ClusterEventLogAbsent(string log) : base($"{log} does not exist") { }
}

/// <summary>
/// Reads this node's own event logs for a cluster run (job type <c>cluster_events</c>): read-only, two fixed sets, bounded in
/// number, size and time. Another node's log is read by that node's own agent, never over the network.
/// </summary>
public sealed class ClusterEventReader
{
    public const string CommandType = "cluster_events";
    public const int MaxEvents = 60;
    public const int MaxText = 1200;
    public static readonly TimeSpan TimeLimit = TimeSpan.FromSeconds(20);
    public const string Clustering = "Microsoft-Windows-FailoverClustering";
    public const string ServiceManager = "Service Control Manager";
    public const int NodeRemoved = 1135, QuorumLost = 1177, ServiceEnded = 7031;

    private static readonly ClusterEventQuery[] ClusterSet =
    {
        new("System", $"(Provider[@Name='{Clustering}'] and (EventID={NodeRemoved} or EventID={QuorumLost})) or " +
                      $"(Provider[@Name='{ServiceManager}'] and EventID={ServiceEnded})"),
    };

    private static readonly ClusterEventQuery[] MovesSet = new[]
    {
        "Microsoft-Windows-Hyper-V-VMMS-Admin", "Microsoft-Windows-Hyper-V-High-Availability-Admin", "Microsoft-Windows-Hyper-V-Worker-Admin",
    }.Select(log => new ClusterEventQuery(log, "Level=1 or Level=2 or Level=3")).ToArray();   // critical, error, warning

    public static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        DefaultIgnoreCondition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull,
    };

    private static readonly Regex Spaces = new(@"\s+", RegexOptions.CultureInvariant);
    private readonly IClusterEventSource _source;
    private readonly Func<DateTimeOffset> _now;

    public ClusterEventReader(IClusterEventSource source, Func<DateTimeOffset> now)
    {
        _source = source;
        _now = now;
    }

    public static IReadOnlyList<ClusterEventQuery> Queries(string set) => set == ClusterEventRequest.Cluster ? ClusterSet : MovesSet;

    /// <summary>The query with its time range, as the event log takes it</summary>
    public static string XPath(ClusterEventQuery query, DateTimeOffset since, DateTimeOffset? until)
    {
        static string At(DateTimeOffset t) => t.UtcDateTime.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'", CultureInfo.InvariantCulture);
        return $"*[System[({query.Filter}) and TimeCreated[@SystemTime>='{At(since)}'" + (until is { } u ? $" and @SystemTime<='{At(u)}'" : "") + "]]]";
    }

    /// <summary>Never throws; what was not read says why</summary>
    public ClusterEventReport Run(string? payload, string localNode, string? agentVersion, CancellationToken ct)
    {
        var watch = Stopwatch.StartNew();
        var report = new ClusterEventReport { Node = localNode, AgentVersion = agentVersion, ReadAt = _now() };
        var request = ClusterEventRequest.Parse(payload, report.ReadAt, out var error);
        if (request == null)
        {
            report.Error = error;
            return report;
        }
        (report.RunId, report.Set, report.Since) = (request.RunId, request.Set, request.Since);
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(ct);
        limit.CancelAfter(TimeLimit);
        var found = new List<ClusterEvent>();
        IReadOnlyCollection<string>? services = null;
        // 7031 of another service: never one of the events that count, however many there are
        bool Counts(int id, string provider, string? about) => id != ServiceEnded || provider != ServiceManager
            || (services ??= _source.ClusterServiceNames()).Contains(about ?? "", StringComparer.OrdinalIgnoreCase);
        foreach (var query in Queries(request.Set))
        {
            var count = 0;
            try
            {
                limit.Token.ThrowIfCancellationRequested();
                foreach (var e in _source.Read(query, request.Since, request.Until, Counts, MaxEvents + 1, limit.Token))
                {
                    if (++count > MaxEvents)
                    {
                        report.Truncated = true;
                        count = MaxEvents;
                        break;
                    }
                    found.Add(e with { Text = Short(e.Text), About = e.Id == NodeRemoved && e.Provider == Clustering ? e.About : null });
                }
                report.Logs.Add(new ClusterEventLog(query.Log, count, null));
            }
            catch (ClusterEventLogAbsent ex)
            {
                // the System log is on every Windows: without it nothing was read, that is not "no event"
                report.Logs.Add(request.Set == ClusterEventRequest.Cluster
                    ? new ClusterEventLog(query.Log, 0, ex.Message) : new ClusterEventLog(query.Log, 0, null, true));
            }
            catch (Exception ex)
            {
                report.Logs.Add(new ClusterEventLog(query.Log, count, limit.IsCancellationRequested
                    ? $"not read within {(int)TimeLimit.TotalSeconds} s" : $"{ex.GetType().Name}: {ex.Message}"));
            }
        }
        // the newest are kept, shown in the order they happened
        report.Truncated |= found.Count > MaxEvents;
        report.Events = found.OrderByDescending(e => e.Time).Take(MaxEvents).OrderBy(e => e.Time).ThenBy(e => e.RecordId).ToList();
        report.Ms = watch.ElapsedMilliseconds;
        return report;
    }

    public static string Short(string? text)
    {
        var line = Spaces.Replace(text ?? "", " ").Trim();
        return line.Length <= MaxText ? line : line[..MaxText] + " ...";
    }
}
