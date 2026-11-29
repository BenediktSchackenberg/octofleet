using System.Collections.Concurrent;
using System.Management;
using System.Text.Json;

namespace OctofleetAgent.Service.Security;

/// <summary>
/// Monitors process creation and termination through the kernel's process traces (WMI
/// Win32_ProcessStartTrace / Win32_ProcessStopTrace: delivered as they happen, nothing is polled). It used
/// __InstanceCreationEvent/__InstanceDeletionEvent WITHIN 1 on Win32_Process, which made WMI list all
/// processes twice a second on every server. Command line and path are read once per started process
/// that is not filtered out (and kept for its end); the user comes from the SID in the trace. Without the
/// traces it falls back to the old WMI events, polled every 10 s. Skips known noisy processes.
/// </summary>
public class ProcessMonitorCollector : BackgroundService
{
    private readonly ILogger<ProcessMonitorCollector> _logger;
    private ConnectionProblems? _uploadProblems;
    // A batch the server could not take (not reachable, timeout, 5xx/429): sent first next time
    private List<object>? _pendingBatch;
    private ConnectionProblems UploadProblems => _uploadProblems ??= new ConnectionProblems(_logger, "Uploading process events");
    private readonly ConcurrentQueue<Dictionary<string, object?>> _eventQueue = new();
    private readonly ConcurrentDictionary<string, (int Count, DateTime First)> _aggregation = new();

    private const int FlushIntervalMs = 5000;
    private const int MaxQueueSize = 10000;
    private const int MaxBatchSize = 200;
    private const int AggregationWindowMs = 2000;

    private static readonly HashSet<string> NoisyProcesses = new(StringComparer.OrdinalIgnoreCase)
    {
        "svchost", "conhost", "WmiPrvSE", "RuntimeBroker", "backgroundTaskHost"
    };

    private ManagementEventWatcher? _createWatcher;
    private ManagementEventWatcher? _deleteWatcher;
    private int _droppedCount;
    // Details of running processes the monitor reported (pid -> start details), for their end
    private readonly ConcurrentDictionary<uint, ProcessDetails> _running = new();
    private const int MaxRunning = 4096;
    private sealed record ProcessDetails(string Name, string? CommandLine, string? Path, string? User, int ParentPid);

    public ProcessMonitorCollector(ILogger<ProcessMonitorCollector> logger)
    {
        _logger = logger;
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        _logger.LogInformation("Process Monitor Collector starting...");
        await Task.Delay(TimeSpan.FromSeconds(15), stoppingToken);

        var config = ServiceConfig.Load();
        if (!config.IsInventoryConfigured)
        {
            _logger.LogWarning("Inventory API not configured, Process Monitor disabled.");
            return;
        }

        var profile = await FetchMonitoringProfileAsync(config);
        if (profile?.Sensors != null && profile.Sensors.TryGetValue("process_monitor", out var enabled) && !enabled)
        {
            _logger.LogInformation("Process Monitor sensor disabled by profile.");
            return;
        }

        if (!StartTraceWatchers())
        {
            try
            {
                StopWatchers();
                // the traces are not available here: the WMI instance events, polled every 10 s (was 1 s)
                _createWatcher = new ManagementEventWatcher(
                    new WqlEventQuery("__InstanceCreationEvent", TimeSpan.FromSeconds(10),
                        "TargetInstance ISA 'Win32_Process'"));
                _createWatcher.EventArrived += (s, e) => OnProcessEvent("process.create", e);
                _createWatcher.Start();

                _deleteWatcher = new ManagementEventWatcher(
                    new WqlEventQuery("__InstanceDeletionEvent", TimeSpan.FromSeconds(10),
                        "TargetInstance ISA 'Win32_Process'"));
                _deleteWatcher.EventArrived += (s, e) => OnProcessEvent("process.terminate", e);
                _deleteWatcher.Start();

                _logger.LogInformation("Process Monitor Collector active (WMI instance events every 10 s).");
            }
            catch (Exception ex)
            {
                _logger.LogWarning(ex, "Failed to start WMI process watchers. Process Monitor disabled.");
                StopWatchers();
                return;
            }
        }

        var lastHealth = DateTime.UtcNow;
        while (!stoppingToken.IsCancellationRequested)
        {
            await Task.Delay(FlushIntervalMs, stoppingToken);

            FlushAggregation();

            if (_pendingBatch is not null || !_eventQueue.IsEmpty)
                await FlushEventsAsync(config);

            if ((DateTime.UtcNow - lastHealth).TotalMinutes >= 5)
            {
                await ReportHealthAsync(config);
                lastHealth = DateTime.UtcNow;
            }
        }

        StopWatchers();
    }

    /// <summary>Subscribes to the kernel's process start and stop traces; false when they are not available</summary>
    private bool StartTraceWatchers()
    {
        try
        {
            _createWatcher = new ManagementEventWatcher(new WqlEventQuery("SELECT * FROM Win32_ProcessStartTrace"));
            _createWatcher.EventArrived += (s, e) => OnTraceStart(e);
            _createWatcher.Start();

            _deleteWatcher = new ManagementEventWatcher(new WqlEventQuery("SELECT * FROM Win32_ProcessStopTrace"));
            _deleteWatcher.EventArrived += (s, e) => OnTraceStop(e);
            _deleteWatcher.Start();

            _logger.LogInformation("Process Monitor Collector active (process traces).");
            return true;
        }
        catch (Exception ex)
        {
            _logger.LogWarning("Process Monitor: process traces not available ({Error}); using WMI instance events", ex.Message);
            return false;
        }
    }

    private void StopWatchers()
    {
        try { _createWatcher?.Stop(); _createWatcher?.Dispose(); } catch { /* stopping */ }
        try { _deleteWatcher?.Stop(); _deleteWatcher?.Dispose(); } catch { /* stopping */ }
        _createWatcher = null;
        _deleteWatcher = null;
    }

    private void OnTraceStart(EventArrivedEventArgs e)
    {
        try
        {
            var ev = e.NewEvent;
            var name = ev["ProcessName"]?.ToString() ?? "";
            if (NoisyProcesses.Contains(Path.GetFileNameWithoutExtension(name))) return;
            var pid = Convert.ToUInt32(ev["ProcessID"] ?? 0u);
            var parentPid = Convert.ToInt32(ev["ParentProcessID"] ?? 0);
            var user = UserFromSid(ev["Sid"] as byte[]);
            // command line and path from the process itself (microseconds, so short-lived processes have them
            // too); WMI by key only when that is not possible (older Windows, protected process). A process
            // that has already ended keeps only its name.
            var (commandLine, path) = NativeProcess.Read(pid);
            if (commandLine == null && path == null)
            {
                try
                {
                    using var process = new ManagementObject($"Win32_Process.Handle=\"{pid}\"");
                    process.Options.Timeout = TimeSpan.FromSeconds(5);
                    process.Get();
                    commandLine = process["CommandLine"]?.ToString();
                    path = process["ExecutablePath"]?.ToString();
                }
                catch { /* ended already, or not readable */ }
            }
            if (_running.Count < MaxRunning)
                _running[pid] = new ProcessDetails(name, commandLine, path, user, parentPid);
            Enqueue("process.create", name, (int)pid, parentPid, commandLine, path, user);
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Error processing a process start trace");
        }
    }

    private void OnTraceStop(EventArrivedEventArgs e)
    {
        try
        {
            var ev = e.NewEvent;
            var name = ev["ProcessName"]?.ToString() ?? "";
            var pid = Convert.ToUInt32(ev["ProcessID"] ?? 0u);
            _running.TryRemove(pid, out var started);
            if (NoisyProcesses.Contains(Path.GetFileNameWithoutExtension(name))) return;
            Enqueue("process.terminate", started?.Name ?? name, (int)pid, started?.ParentPid ?? Convert.ToInt32(ev["ParentProcessID"] ?? 0),
                started?.CommandLine, started?.Path, started?.User ?? UserFromSid(ev["Sid"] as byte[]));
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Error processing a process stop trace");
        }
    }

    private static string? UserFromSid(byte[]? sid)
    {
        if (sid == null || sid.Length == 0) return null;
        try
        {
            var identifier = new System.Security.Principal.SecurityIdentifier(sid, 0);
            try
            {
                var account = identifier.Translate(typeof(System.Security.Principal.NTAccount)).Value;
                var slash = account.IndexOf('\\');
                return slash >= 0 ? account[(slash + 1)..] : account;
            }
            catch
            {
                return identifier.Value;   // no name for it (deleted or remote account): the SID
            }
        }
        catch
        {
            return null;
        }
    }

    /// <summary>Queues one event (aggregation and queue limit as before)</summary>
    private void Enqueue(string eventType, string name, int pid, int parentPid, string? commandLine, string? path, string? user)
    {
        var aggKey = $"{eventType}:{name}";
        var now = DateTime.UtcNow;
        _aggregation.AddOrUpdate(aggKey, (1, now), (_, prev) => (prev.Count + 1, prev.First));
        if (_eventQueue.Count >= MaxQueueSize)
        {
            Interlocked.Increment(ref _droppedCount);
            return;
        }
        _eventQueue.Enqueue(new Dictionary<string, object?>
        {
            ["event_type"] = eventType,
            ["node_id"] = Environment.MachineName,
            ["timestamp"] = now.ToString("o"),
            ["user"] = new { username = user ?? Environment.UserName },
            ["process"] = new { name, pid, parent_pid = parentPid, command_line = commandLine, path },
            ["success"] = true,
            ["metadata"] = new { }
        });
    }

    private void OnProcessEvent(string eventType, EventArrivedEventArgs e)
    {
        try
        {
            var target = (ManagementBaseObject)e.NewEvent["TargetInstance"];
            var name = target["Name"]?.ToString() ?? "";
            var pid = Convert.ToInt32(target["ProcessId"] ?? 0);
            var parentPid = Convert.ToInt32(target["ParentProcessId"] ?? 0);
            var commandLine = target["CommandLine"]?.ToString();
            var path = target["ExecutablePath"]?.ToString();

            if (NoisyProcesses.Contains(Path.GetFileNameWithoutExtension(name)))
                return;

            // Aggregation: suppress rapid spawns of same process
            var aggKey = $"{eventType}:{name}";
            var now = DateTime.UtcNow;
            _aggregation.AddOrUpdate(aggKey,
                (1, now),
                (_, prev) => (prev.Count + 1, prev.First));

            if (_eventQueue.Count >= MaxQueueSize)
            {
                Interlocked.Increment(ref _droppedCount);
                return;
            }

            string? user = null;
            try
            {
                var ownerParams = new object[] { "", "" };
                var mo = target as ManagementObject;
                if (mo != null)
                {
                    mo.InvokeMethod("GetOwner", ownerParams);
                    user = ownerParams[0]?.ToString();
                }
            }
            catch { /* best effort */ }

            _eventQueue.Enqueue(new Dictionary<string, object?>
            {
                ["event_type"] = eventType,
                ["node_id"] = Environment.MachineName,
                ["timestamp"] = now.ToString("o"),
                ["user"] = new { username = user ?? Environment.UserName },
                ["process"] = new { name, pid, parent_pid = parentPid, command_line = commandLine, path },
                ["success"] = true,
                ["metadata"] = new { }
            });
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Error processing WMI process event");
        }
    }

    private void FlushAggregation()
    {
        var now = DateTime.UtcNow;
        foreach (var kvp in _aggregation)
        {
            if ((now - kvp.Value.First).TotalMilliseconds > AggregationWindowMs)
            {
                _aggregation.TryRemove(kvp.Key, out _);
            }
        }
    }

    private async Task FlushEventsAsync(ServiceConfig config)
    {
        // the batch kept after a failed upload first; check the size before taking an event out of
        // the queue (the other order dropped one event with every full batch)
        var batch = _pendingBatch ?? new List<object>();
        _pendingBatch = null;
        var count = batch.Count;
        while (count < MaxBatchSize && _eventQueue.TryDequeue(out var evt))
        {
            batch.Add(evt);
            count++;
        }
        if (batch.Count == 0) return;

        try
        {
            using var client = AgentHttp.Create(TimeSpan.FromSeconds(10));
            client.DefaultRequestHeaders.Add("X-API-Key", config.InventoryApiKey);
            var payload = JsonSerializer.Serialize(new { events = batch });
            var resp = await client.PostAsync(
                $"{config.InventoryApiUrl.TrimEnd('/')}/api/v1/ingest/events/normalized",
                new StringContent(payload, System.Text.Encoding.UTF8, "application/json"));
            if (resp.IsSuccessStatusCode)
                UploadProblems.Success();
            else if (AgentHttp.IsRetryable(resp.StatusCode))
            {
                _pendingBatch = batch;
                UploadProblems.Report(new HttpRequestException($"HTTP {(int)resp.StatusCode} {resp.StatusCode}", null, resp.StatusCode));
            }
            else
                _logger.LogWarning("Failed to flush process events: {Status} - {Count} events dropped", resp.StatusCode, batch.Count);
        }
        catch (Exception ex)
        {
            if (AgentHttp.IsTransient(ex)) _pendingBatch = batch;
            if (!UploadProblems.Report(ex)) _logger.LogWarning(ex, "Error flushing process events - {Count} events dropped", batch.Count);
        }
    }

    private async Task ReportHealthAsync(ServiceConfig config)
    {
        try
        {
            using var client = AgentHttp.Create(TimeSpan.FromSeconds(10));
            client.DefaultRequestHeaders.Add("X-API-Key", config.InventoryApiKey);
            var health = new Dictionary<string, object?>
            {
                ["event_type"] = "agent.health",
                ["node_id"] = Environment.MachineName,
                ["timestamp"] = DateTime.UtcNow.ToString("o"),
                ["metadata"] = new { sensor = "process_monitor", queue_depth = _eventQueue.Count, drop_count = _droppedCount }
            };
            var payload = JsonSerializer.Serialize(new { events = new[] { health } });
            await client.PostAsync(
                $"{config.InventoryApiUrl.TrimEnd('/')}/api/v1/ingest/events/normalized",
                new StringContent(payload, System.Text.Encoding.UTF8, "application/json"));
        }
        catch { /* best effort */ }
    }

    private async Task<MonitoringProfile?> FetchMonitoringProfileAsync(ServiceConfig config)
    {
        try
        {
            using var client = AgentHttp.Create(TimeSpan.FromSeconds(10));
            client.DefaultRequestHeaders.Add("X-API-Key", config.InventoryApiKey);
            var response = await client.GetAsync(
                $"{config.InventoryApiUrl.TrimEnd('/')}/api/v1/monitoring/nodes/{Environment.MachineName}/effective-policy");
            if (!response.IsSuccessStatusCode) return null;
            var json = await response.Content.ReadAsStringAsync();
            var doc = JsonDocument.Parse(json);
            var policy = doc.RootElement.GetProperty("policy");
            if (policy.ValueKind == JsonValueKind.Null) return null;
            return new MonitoringProfile
            {
                Sensors = policy.TryGetProperty("sensors", out var s) ? s.Deserialize<Dictionary<string, bool>>() : null
            };
        }
        catch { return null; }
    }

    private class MonitoringProfile
    {
        public Dictionary<string, bool>? Sensors { get; set; }
    }
}
