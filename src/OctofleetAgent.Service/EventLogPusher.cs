using System.Diagnostics.Eventing.Reader;
using System.Diagnostics;
using System.Net.Http.Json;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace OctofleetAgent.Service;

/// <summary>
/// Background service that periodically pushes Windows Event Log entries to the backend: errors,
/// warnings and critical events of System and Application, failure audits of Security, and the
/// Information events of <see cref="EventLogQueries.Allowlist"/> (reboots and shutdowns, new services,
/// installed updates). Each log is read from a bookmark (the last record number sent) with an event log
/// query, so only new entries are read; the bookmark moves only after a successful push, and the record
/// number goes along so the server stores an entry once.
/// </summary>
public class EventLogPusher : BackgroundService
{
    private readonly ILogger<EventLogPusher> _logger;
    private readonly ServiceConfig _config;
    private readonly HttpClient _httpClient;
    private readonly string _nodeId;
    
    private DateTime _lastPushTime = DateTime.MinValue;
    // Per log: the last record number sent (null: none yet - read the last InitialLookbackHours)
    private readonly Dictionary<string, long?> _bookmarks = new();
    
    // Push every 5 minutes by default
    private const int DefaultPushIntervalMinutes = 5;
    // Without a bookmark (agent start, cleared log): the last 24 hours
    private const int InitialLookbackHours = 24;
    // Max events per push; the rest follows from the bookmark at the next push
    private const int MaxEventsPerPush = 500;

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull
    };

    public EventLogPusher(ILogger<EventLogPusher> logger, ServiceConfig config)
    {
        _logger = logger;
        _config = config;
        _httpClient = AgentHttp.Create(TimeSpan.FromSeconds(30));
        _nodeId = Environment.MachineName.ToUpperInvariant();
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        _logger.LogInformation("EventLogPusher started for node {NodeId}", _nodeId);

        // Wait for inventory config to be ready
        while (!stoppingToken.IsCancellationRequested)
        {
            var config = ServiceConfig.Load();
            if (!string.IsNullOrEmpty(config.InventoryApiUrl) && !string.IsNullOrEmpty(config.InventoryApiKey))
                break;
            await Task.Delay(5000, stoppingToken);
        }

        // Initial delay to let other services start first
        await Task.Delay(TimeSpan.FromSeconds(30), stoppingToken);

        // Initial push
        await PushEventLogs(stoppingToken);
        _lastPushTime = DateTime.UtcNow;

        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                await Task.Delay(TimeSpan.FromMinutes(DefaultPushIntervalMinutes), stoppingToken);
                await PushEventLogs(stoppingToken);
                _lastPushTime = DateTime.UtcNow;
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
            {
                break;
            }
            catch (Exception ex)
            {
                _logger.LogWarning(ex, "Error pushing event logs, will retry next interval");
                await Task.Delay(TimeSpan.FromMinutes(1), stoppingToken);
            }
        }
    }

    private async Task PushEventLogs(CancellationToken ct)
    {
        var config = ServiceConfig.Load();
        if (string.IsNullOrEmpty(config.InventoryApiUrl) || string.IsNullOrEmpty(config.InventoryApiKey))
        {
            _logger.LogDebug("EventLogPusher: No inventory API configured, skipping");
            return;
        }

        var (events, bookmarks) = CollectEventLogs();

        if (events.Count == 0)
        {
            foreach (var (log, bookmark) in bookmarks) _bookmarks[log] = bookmark;   // e.g. a cleared log
            _logger.LogDebug("No new event log entries to push");
            return;
        }

        _logger.LogInformation("Pushing {Count} event log entries to backend", events.Count);

        try
        {
            var url = $"{config.InventoryApiUrl.TrimEnd('/')}/api/v1/nodes/{_nodeId}/eventlog";
            
            using var request = new HttpRequestMessage(HttpMethod.Post, url);
            request.Headers.Add("X-API-Key", config.InventoryApiKey);
            request.Content = JsonContent.Create(new { events }, options: JsonOptions);

            using var response = await _httpClient.SendAsync(request, ct);
            
            if (response.IsSuccessStatusCode)
            {
                _logger.LogInformation("Successfully pushed {Count} event log entries", events.Count);
                // Only now: a failed push is read and sent again (the server keeps each record once)
                foreach (var (log, bookmark) in bookmarks) _bookmarks[log] = bookmark;
            }
            else
            {
                var body = await response.Content.ReadAsStringAsync(ct);
                _logger.LogWarning("Failed to push event logs: {Status} - {Body}", response.StatusCode, body);
            }
        }
        catch (HttpRequestException ex)
        {
            _logger.LogWarning(ex, "HTTP error pushing event logs");
        }
    }

    /// <summary>New entries of each log since its bookmark, oldest first, at most MaxEventsPerPush in all,
    /// and the bookmarks to keep once they are pushed.</summary>
    private (List<EventLogEntry> Events, Dictionary<string, long?> Bookmarks) CollectEventLogs()
    {
        var events = new List<EventLogEntry>();
        var bookmarks = new Dictionary<string, long?>();
        foreach (var logName in EventLogQueries.Logs)
        {
            _bookmarks.TryGetValue(logName, out var bookmark);
            bookmarks[logName] = bookmark;
            if (events.Count >= MaxEventsPerPush) continue;   // this log's turn comes at the next push
            var query = EventLogQueries.Query(logName, bookmark,
                bookmark == null ? DateTime.UtcNow.AddHours(-InitialLookbackHours) : null);
            var read = new List<long>();
            try
            {
                using var reader = new EventLogReader(new EventLogQuery(logName, PathType.LogName, query));
                while (events.Count < MaxEventsPerPush && reader.ReadEvent() is { } record)
                {
                    using (record)
                    {
                        var (level, levelName) = EventLogQueries.Level(record.Level, record.Keywords);
                        events.Add(new EventLogEntry
                        {
                            LogName = logName,
                            RecordId = record.RecordId,
                            Timestamp = (record.TimeCreated ?? DateTime.Now).ToUniversalTime(),
                            Level = level,
                            LevelName = levelName,
                            Source = record.ProviderName ?? "Unknown",
                            EventId = record.Id,
                            Message = TruncateMessage(Describe(record)),
                            MachineName = record.MachineName,
                        });
                        if (record.RecordId is long id) read.Add(id);
                    }
                }
                var newest = read.Count == 0 && bookmark != null ? NewestRecordId(logName) : null;
                bookmarks[logName] = EventLogQueries.NextBookmark(bookmark, read, newest);
            }
            catch (UnauthorizedAccessException)
            {
                _logger.LogDebug("No permission to read {LogName} event log", logName);
            }
            catch (Exception ex)
            {
                _logger.LogDebug(ex, "Could not read {LogName} event log", logName);
            }
        }
        return (events, bookmarks);
    }

    /// <summary>The newest record number of a log (to notice a cleared log), null when unreadable</summary>
    private static long? NewestRecordId(string logName)
    {
        try
        {
            using var reader = new EventLogReader(new EventLogQuery(logName, PathType.LogName) { ReverseDirection = true });
            using var newest = reader.ReadEvent();
            return newest?.RecordId;
        }
        catch
        {
            return null;
        }
    }

    /// <summary>The event's message; its raw values when the provider's message file is missing</summary>
    private static string? Describe(EventRecord record)
    {
        try
        {
            var text = record.FormatDescription();
            if (!string.IsNullOrWhiteSpace(text)) return text;
        }
        catch
        {
            // provider not installed or message file unreadable: fall back to the values
        }
        try
        {
            return string.Join(" | ", record.Properties.Select(p => p.Value?.ToString()).Where(v => !string.IsNullOrEmpty(v)));
        }
        catch
        {
            return null;
        }
    }

    private static string? TruncateMessage(string? message)
    {
        if (string.IsNullOrEmpty(message))
            return null;
        return message.Length > 2000 ? message[..2000] + "..." : message;
    }

    private class EventLogEntry
    {
        public string LogName { get; set; } = "";
        /// <summary>The log's record number: the server stores each record once</summary>
        public long? RecordId { get; set; }
        public DateTime Timestamp { get; set; }
        public int Level { get; set; }
        public string? LevelName { get; set; }
        public string Source { get; set; } = "";
        public int EventId { get; set; }
        public string? Message { get; set; }
        public string? Category { get; set; }
        public string? MachineName { get; set; }
    }
}
