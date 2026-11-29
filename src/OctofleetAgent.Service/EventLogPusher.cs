using System.Diagnostics.Eventing.Reader;
using System.Diagnostics;
using System.Net.Http.Json;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace OctofleetAgent.Service;

/// <summary>
/// Background service that pushes Windows Event Log entries to the backend: errors, warnings and critical
/// events of System and Application, failure audits of Security, and the Information events of
/// <see cref="EventLogQueries.Allowlist"/> (reboots and shutdowns, new services, installed updates).
/// After a start each log is read once from the last 24 hours (an event log query); from then on the
/// event log service delivers new matching entries itself (an <see cref="EventLogWatcher"/> per log,
/// subscribed from the last record read, so nothing falls between) - no log is read again while nothing
/// happens. Entries wait in a bounded buffer and are sent after a quiet moment (a burst is one push); a
/// failed push keeps them. A log whose subscription fails is read with its query every 5 minutes, from its
/// bookmark (the last record number sent), as before. The record number goes along, so the server stores
/// an entry once.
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
    // Subscriptions: wait this long after an entry for more of the same burst, then push
    private static readonly TimeSpan Quiet = TimeSpan.FromSeconds(10);
    // Entries kept while the server is unreachable (oldest dropped beyond; the 24 h re-read at the next
    // start and the server's record numbers fill such a gap)
    private const int BufferCapacity = 5000;

    private readonly EventBuffer<EventLogEntry> _buffer = new(BufferCapacity);
    private readonly Dictionary<string, EventLogWatcher> _watchers = new();
    // Per log: the bookmark of the last record read (where a subscription starts)
    private readonly Dictionary<string, EventBookmark?> _positions = new();
    // Per log: the last record number a subscription delivered (where polling continues if it fails)
    private readonly System.Collections.Concurrent.ConcurrentDictionary<string, long> _delivered = new();
    // Logs read by query every 5 minutes: no subscription (yet), or it failed
    private readonly HashSet<string> _polled = new(EventLogQueries.Logs);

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

        try
        {
            // The last 24 hours of each log, pushed in batches; then subscribe from the last record read
            await CatchUp(stoppingToken);
            foreach (var log in EventLogQueries.Logs) Subscribe(log);

            var nextPoll = DateTime.UtcNow.AddMinutes(DefaultPushIntervalMinutes);
            while (!stoppingToken.IsCancellationRequested)
            {
                try
                {
                    var until = nextPoll - DateTime.UtcNow;
                    if (until > TimeSpan.Zero && await _buffer.WaitAsync(until, stoppingToken))
                        await Task.Delay(Quiet, stoppingToken);   // the rest of the burst
                    if (DateTime.UtcNow >= nextPoll)
                    {
                        ResubscribeFailed();
                        if (_polled.Count > 0) await PushEventLogs(stoppingToken);
                        nextPoll = DateTime.UtcNow.AddMinutes(DefaultPushIntervalMinutes);
                    }
                    if (!await PushBuffered(stoppingToken))
                        await Task.Delay(TimeSpan.FromMinutes(1), stoppingToken);   // server unreachable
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
        catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
        {
            // stopping
        }
        finally
        {
            foreach (var watcher in _watchers.Values) StopWatcher(watcher);
            _watchers.Clear();
        }
    }

    /// <summary>The first read after a start, by query, in batches until every log is read up to now</summary>
    private async Task CatchUp(CancellationToken ct)
    {
        for (var round = 0; round < 100 && !ct.IsCancellationRequested; round++)
        {
            var (count, full) = await PushEventLogs(ct);
            if (count < 0)
            {
                await Task.Delay(TimeSpan.FromMinutes(1), ct);   // push failed: the same entries again
                continue;
            }
            if (!full) return;   // everything read
        }
    }

    /// <summary>Lets the event log service deliver new entries of a log (from the last record read);
    /// false when that is not possible - the log is then read by query every 5 minutes.</summary>
    private bool Subscribe(string log)
    {
        try
        {
            _positions.TryGetValue(log, out var position);
            // nothing read after the start: from the newest record of the log, so nothing falls between
            position ??= NewestBookmark(log);
            var query = new EventLogQuery(log, PathType.LogName, EventLogQueries.Query(log, null, null));
            var watcher = position != null ? new EventLogWatcher(query, position, true) : new EventLogWatcher(query);
            watcher.EventRecordWritten += (_, e) => OnRecord(log, e);
            watcher.Enabled = true;
            _watchers[log] = watcher;
            lock (_polled) _polled.Remove(log);
            _logger.LogInformation("EventLogPusher: subscribed to the {Log} event log", log);
            return true;
        }
        catch (Exception ex)
        {
            _logger.LogWarning("EventLogPusher: no subscription to the {Log} event log ({Error}); reading it every {Minutes} minutes",
                log, ex.Message, DefaultPushIntervalMinutes);
            lock (_polled) _polled.Add(log);
            return false;
        }
    }

    /// <summary>Runs on the event log's thread: never throws, never blocks</summary>
    private void OnRecord(string log, EventRecordWrittenEventArgs e)
    {
        try
        {
            if (e.EventException != null)
            {
                // the subscription broke (e.g. the EventLog service restarted): poll until it is renewed
                _logger.LogWarning("EventLogPusher: the {Log} subscription failed ({Error}); reading it by query", log, e.EventException.Message);
                lock (_polled) _polled.Add(log);
                return;
            }
            using var record = e.EventRecord;
            if (record == null) return;
            _buffer.Add(ToEntry(log, record));
            if (record.RecordId is long id) _delivered[log] = id;
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "EventLogPusher: an entry of {Log} could not be read", log);
        }
    }

    /// <summary>Logs whose subscription failed: subscribe again from the last record delivered</summary>
    private void ResubscribeFailed()
    {
        string[] failed;
        lock (_polled) failed = _polled.Where(_watchers.ContainsKey).ToArray();
        foreach (var log in failed)
        {
            StopWatcher(_watchers[log]);
            _watchers.Remove(log);
            // continue polling from what the subscription delivered
            if (_delivered.TryGetValue(log, out var id) && (!_bookmarks.TryGetValue(log, out var b) || b is null || b < id))
                _bookmarks[log] = id;
            _positions[log] = null;
        }
        foreach (var log in EventLogQueries.Logs.Where(l => !_watchers.ContainsKey(l)))
        {
            // the query brings the log up to now first, then the subscription takes over from there
            if (_positions.TryGetValue(log, out var p) && p != null) Subscribe(log);
        }
    }

    private void StopWatcher(EventLogWatcher watcher)
    {
        try
        {
            watcher.Enabled = false;
            watcher.Dispose();
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "EventLogPusher: stopping a subscription failed");
        }
    }

    /// <summary>The bookmark of the newest record of a log, null when it is empty or unreadable</summary>
    private static EventBookmark? NewestBookmark(string logName)
    {
        try
        {
            using var reader = new EventLogReader(new EventLogQuery(logName, PathType.LogName) { ReverseDirection = true });
            using var newest = reader.ReadEvent();
            return newest?.Bookmark;
        }
        catch
        {
            return null;
        }
    }

    /// <summary>Sends what the subscriptions delivered, in batches; false when the server did not take it</summary>
    private async Task<bool> PushBuffered(CancellationToken ct)
    {
        var dropped = _buffer.TakeDropped();
        if (dropped > 0)
            _logger.LogWarning("EventLogPusher: {Count} event log entries dropped while the server was unreachable", dropped);
        while (_buffer.Count > 0 && !ct.IsCancellationRequested)
        {
            var batch = _buffer.Take(MaxEventsPerPush);
            if (!await Send(batch, ct))
            {
                _buffer.ReturnToFront(batch);
                return false;
            }
        }
        return true;
    }

    /// <summary>Reads the polled logs from their bookmarks and pushes; (entries sent or -1 when the push
    /// failed, whether a log had more than fit into this push)</summary>
    private async Task<(int Count, bool Full)> PushEventLogs(CancellationToken ct)
    {
        string[] logs;
        lock (_polled) logs = _polled.ToArray();
        var (events, bookmarks, positions) = CollectEventLogs(logs);
        var full = events.Count >= MaxEventsPerPush;

        if (events.Count == 0)
        {
            foreach (var (log, bookmark) in bookmarks) _bookmarks[log] = bookmark;   // e.g. a cleared log
            foreach (var (log, position) in positions) _positions[log] = position;
            _logger.LogDebug("No new event log entries to push");
            return (0, false);
        }

        if (!await Send(events, ct)) return (-1, full);
        // Only now: a failed push is read and sent again (the server keeps each record once)
        foreach (var (log, bookmark) in bookmarks) _bookmarks[log] = bookmark;
        foreach (var (log, position) in positions) _positions[log] = position;
        return (events.Count, full);
    }

    /// <summary>POSTs entries; true when the server took them</summary>
    private async Task<bool> Send(List<EventLogEntry> events, CancellationToken ct)
    {
        var config = ServiceConfig.Load();
        if (string.IsNullOrEmpty(config.InventoryApiUrl) || string.IsNullOrEmpty(config.InventoryApiKey))
        {
            _logger.LogDebug("EventLogPusher: No inventory API configured, skipping");
            return false;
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
                return true;
            }
            var body = await response.Content.ReadAsStringAsync(ct);
            _logger.LogWarning("Failed to push event logs: {Status} - {Body}", response.StatusCode, body);
            return false;
        }
        catch (HttpRequestException ex)
        {
            _logger.LogWarning(ex, "HTTP error pushing event logs");
            return false;
        }
        catch (TaskCanceledException) when (!ct.IsCancellationRequested)
        {
            _logger.LogWarning("Timeout pushing event logs");
            return false;
        }
    }

    private static EventLogEntry ToEntry(string logName, EventRecord record)
    {
        var (level, levelName) = EventLogQueries.Level(record.Level, record.Keywords);
        return new EventLogEntry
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
        };
    }

    /// <summary>New entries of the given logs since their bookmarks, oldest first, at most MaxEventsPerPush
    /// in all, the bookmarks to keep once they are pushed, and where a subscription would continue.</summary>
    private (List<EventLogEntry> Events, Dictionary<string, long?> Bookmarks, Dictionary<string, EventBookmark?> Positions)
        CollectEventLogs(IEnumerable<string> logs)
    {
        var events = new List<EventLogEntry>();
        var bookmarks = new Dictionary<string, long?>();
        var positions = new Dictionary<string, EventBookmark?>();
        foreach (var logName in logs)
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
                        events.Add(ToEntry(logName, record));
                        if (record.RecordId is long id) read.Add(id);
                        positions[logName] = record.Bookmark;
                    }
                }
                var newest = read.Count == 0 && bookmark != null ? NewestRecordId(logName) : null;
                bookmarks[logName] = EventLogQueries.NextBookmark(bookmark, read, newest);
                // read up to now without a match: a subscription starts from the newest record
                if (!positions.ContainsKey(logName) && events.Count < MaxEventsPerPush) positions[logName] = NewestBookmark(logName);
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
        return (events, bookmarks, positions);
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
