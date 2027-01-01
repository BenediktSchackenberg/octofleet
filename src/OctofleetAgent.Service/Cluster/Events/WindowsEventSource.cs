using System.Diagnostics.Eventing.Reader;

namespace OctofleetAgent.Service.Cluster.Events;

/// <summary>This node's own event logs (EventLogReader, the local computer only)</summary>
public sealed class WindowsEventSource : IClusterEventSource
{
    private const string ClusterService = "ClusSvc";
    private static readonly TimeSpan ReadLimit = TimeSpan.FromSeconds(5);

    public IEnumerable<ClusterEvent> Read(ClusterEventQuery query, DateTimeOffset since, DateTimeOffset? until, Func<int, string, string?, bool> counts, int max,
        CancellationToken ct)
    {
        var list = new List<ClusterEvent>();
        try
        {
            using var reader = new EventLogReader(new EventLogQuery(query.Log, PathType.LogName, ClusterEventReader.XPath(query, since, until))
            {
                ReverseDirection = true,
            });
            while (list.Count < max && reader.ReadEvent(ReadLimit) is { } record)
                using (record)
                {
                    ct.ThrowIfCancellationRequested();
                    if (!counts(record.Id, record.ProviderName ?? "", First(record)))
                        continue;
                    list.Add(new ClusterEvent(record.RecordId, new DateTimeOffset((record.TimeCreated ?? DateTime.Now).ToUniversalTime()), record.Id,
                        record.Level ?? 0, record.ProviderName ?? "", query.Log, Text(record), First(record)));
                }
        }
        catch (EventLogNotFoundException)
        {
            throw new ClusterEventLogAbsent(query.Log);
        }
        return list;
    }

    public IReadOnlyCollection<string> ClusterServiceNames()
    {
        try
        {
            using var service = new System.ServiceProcess.ServiceController(ClusterService);
            return new[] { ClusterService, service.DisplayName };
        }
        catch (InvalidOperationException)
        {
            return new[] { ClusterService };
        }
    }

    /// <summary>The event's first value: the node that 1135 names, the service that 7031 names</summary>
    private static string? First(EventRecord record)
    {
        try { return record.Properties.Count > 0 ? record.Properties[0].Value?.ToString() : null; }
        catch (EventLogException) { return null; }
    }

    /// <summary>The event's text; its values when the provider's texts are missing</summary>
    private static string Text(EventRecord record)
    {
        try
        {
            if (record.FormatDescription() is { } text && !string.IsNullOrWhiteSpace(text))
                return text;
        }
        catch (EventLogException) { }
        try { return string.Join(" | ", record.Properties.Select(p => p.Value?.ToString()).Where(v => !string.IsNullOrEmpty(v))); }
        catch (EventLogException) { return ""; }
    }
}
