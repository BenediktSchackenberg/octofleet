using System.Collections.Concurrent;
using System.Diagnostics.Eventing.Reader;
using System.ServiceProcess;
using System.Text.Json;
using Microsoft.Win32;

namespace OctofleetAgent.Service.Security;

/// <summary>
/// Monitors Windows service changes: installs, removals, state changes and config modifications; flags
/// suspicious services (temp paths, user dirs). The services are read through the Service Control Manager
/// (ServiceController, a few milliseconds) and compared with the last snapshot - right after the Service
/// Control Manager logs a change (System log 7036 state, 7040 start type, 7045 install; a subscription,
/// no polling) and every 30 s as a safety net (a removal logs nothing). It used three WMI queries on
/// Win32_Service every 10 s, which kept WMI busy on every server.
/// </summary>
public class ServiceChangeCollector : BackgroundService
{
    private readonly ILogger<ServiceChangeCollector> _logger;
    private ConnectionProblems? _uploadProblems;
    // A batch the server could not take (not reachable, timeout, 5xx/429): sent first next time
    private List<object>? _pendingBatch;
    private ConnectionProblems UploadProblems => _uploadProblems ??= new ConnectionProblems(_logger, "Uploading service events");
    private readonly ConcurrentQueue<Dictionary<string, object?>> _eventQueue = new();

    private const int FlushIntervalMs = 5000;
    private const int MaxQueueSize = 10000;
    private const int MaxBatchSize = 200;

    private Dictionary<string, ServiceState> _serviceSnapshot = new(StringComparer.OrdinalIgnoreCase);
    private EventLogWatcher? _scmWatcher;
    // set by the Service Control Manager subscription (its thread), taken by the loop
    private readonly SemaphoreSlim _changed = new(0, int.MaxValue);
    private static readonly TimeSpan SafetyInterval = TimeSpan.FromSeconds(30);
    private int _droppedCount;

    private static readonly string[] SuspiciousPaths = new[]
    {
        @"\temp\", @"\tmp\", @"\appdata\", @"\users\", @"\downloads\", @"\desktop\"
    };

    public ServiceChangeCollector(ILogger<ServiceChangeCollector> logger)
    {
        _logger = logger;
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        _logger.LogInformation("Service Change Collector starting...");
        await Task.Delay(TimeSpan.FromSeconds(15), stoppingToken);

        var config = ServiceConfig.Load();
        if (!config.IsInventoryConfigured)
        {
            _logger.LogWarning("Inventory API not configured, Service Change Collector disabled.");
            return;
        }

        var sensorEnabled = await FetchSensorEnabledAsync(config, "service_changes");
        if (sensorEnabled == false)
        {
            _logger.LogInformation("Service Changes sensor disabled by profile.");
            return;
        }

        // Take initial snapshot
        _serviceSnapshot = TakeServiceSnapshot() ?? new(StringComparer.OrdinalIgnoreCase);
        _logger.LogInformation("Service Change Collector: initial snapshot of {Count} services", _serviceSnapshot.Count);

        try
        {
            var query = new EventLogQuery("System", PathType.LogName,
                "*[System[Provider[@Name='Service Control Manager'] and (EventID=7036 or EventID=7040 or EventID=7045)]]");
            _scmWatcher = new EventLogWatcher(query);
            _scmWatcher.EventRecordWritten += (_, e) =>
            {
                try { e.EventRecord?.Dispose(); } catch { /* only the signal matters */ }
                _changed.Release();
            };
            _scmWatcher.Enabled = true;
            _logger.LogInformation("Service Change Collector active (Service Control Manager events).");
        }
        catch (Exception ex)
        {
            // no subscription: the comparison every 30 s still finds every change
            _logger.LogWarning("Service Change Collector: no subscription to the Service Control Manager events ({Error}); comparing every {Seconds} s",
                ex.Message, SafetyInterval.TotalSeconds);
        }

        var lastHealth = DateTime.UtcNow;
        var lastCompare = DateTime.UtcNow;
        try
        {
            while (!stoppingToken.IsCancellationRequested)
            {
                try
                {
                    if (await _changed.WaitAsync(TimeSpan.FromMilliseconds(FlushIntervalMs), stoppingToken))
                    {
                        await Task.Delay(1000, stoppingToken);   // the rest of a burst (a restart logs two events)
                        while (_changed.CurrentCount > 0 && _changed.Wait(0)) { }
                        CompareAndQueue();
                        lastCompare = DateTime.UtcNow;
                    }
                    else if (DateTime.UtcNow - lastCompare >= SafetyInterval)
                    {
                        CompareAndQueue();
                        lastCompare = DateTime.UtcNow;
                    }

                    if (_pendingBatch is not null || !_eventQueue.IsEmpty)
                        await FlushEventsAsync(config);

                    if ((DateTime.UtcNow - lastHealth).TotalMinutes >= 5)
                    {
                        await ReportHealthAsync(config);
                        lastHealth = DateTime.UtcNow;
                    }
                }
                catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
                {
                    break;
                }
                catch (Exception ex)
                {
                    // never end the collector over one bad round
                    _logger.LogWarning(ex, "Service Change Collector: a round failed");
                    await Task.Delay(TimeSpan.FromSeconds(30), stoppingToken);
                }
            }
        }
        catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
        {
            // stopping
        }
        finally
        {
            try
            {
                if (_scmWatcher != null) { _scmWatcher.Enabled = false; _scmWatcher.Dispose(); }
            }
            catch { /* stopping anyway */ }
        }
    }

    /// <summary>Reads the services, queues what changed since the last snapshot</summary>
    private void CompareAndQueue()
    {
        var now = TakeServiceSnapshot();
        if (now == null) return;   // not readable this time: keep the old snapshot, compare next time
        var changes = ServiceDiff.Compare(_serviceSnapshot, now);
        _serviceSnapshot = ServiceDiff.Next(_serviceSnapshot, now);
        foreach (var change in changes)
            Queue(change);
    }

    private void Queue(ServiceChange change)
    {
        if (_eventQueue.Count >= MaxQueueSize) { Interlocked.Increment(ref _droppedCount); return; }
        var svc = change.Now ?? change.Before!;
        var suspicious = IsSuspiciousPath(svc.PathName);
        object metadata = change.EventType switch
        {
            "service.remove" => new { service_name = change.Name, display_name = svc.DisplayName },
            "service.install" => new
            {
                service_name = change.Name, display_name = svc.DisplayName,
                start_type = svc.StartMode, path_name = svc.PathName, state = svc.State, suspicious
            },
            _ => new
            {
                service_name = change.Name, display_name = svc.DisplayName,
                start_type = svc.StartMode, path_name = svc.PathName,
                state = svc.State, previous_state = change.Before?.State ?? "", suspicious
            },
        };
        var evt = new Dictionary<string, object?>
        {
            ["event_type"] = change.EventType,
            ["node_id"] = Environment.MachineName,
            ["timestamp"] = DateTime.UtcNow.ToString("o"),
            ["user"] = new { username = Environment.UserName },
            ["process"] = (object?)null,
            ["success"] = true,
            ["metadata"] = metadata,
        };
        if (change.EventType == "service.install") evt["severity"] = suspicious ? "high" : "info";
        _eventQueue.Enqueue(evt);
    }

    private static bool IsSuspiciousPath(string pathName)
    {
        if (string.IsNullOrEmpty(pathName)) return false;
        var lower = pathName.ToLowerInvariant();
        return Array.Exists(SuspiciousPaths, p => lower.Contains(p));
    }

    /// <summary>All services (not drivers, as Win32_Service) through the Service Control Manager; null when
    /// they cannot be listed. A service removed while it is read is left out.</summary>
    private Dictionary<string, ServiceState>? TakeServiceSnapshot()
    {
        ServiceController[] services;
        try
        {
            services = ServiceController.GetServices();
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Service Change Collector: services not readable");
            return null;
        }
        var snapshot = new Dictionary<string, ServiceState>(StringComparer.OrdinalIgnoreCase);
        using var root = OpenServicesKey();
        foreach (var sc in services)
        {
            using (sc)
            {
                try
                {
                    var name = sc.ServiceName;
                    string path = "";
                    try { path = root?.OpenSubKey(name)?.GetValue("ImagePath") as string ?? ""; } catch { /* no path */ }
                    snapshot[name] = new ServiceState(
                        sc.DisplayName,
                        path,
                        ServiceDiff.StartModeName(sc.StartType.ToString()),
                        ServiceDiff.StateName(sc.Status.ToString()));
                }
                catch
                {
                    // removed while reading, or no access: left out this time
                }
            }
        }
        return snapshot;
    }

    private static RegistryKey? OpenServicesKey()
    {
        try { return Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Services"); }
        catch { return null; }
    }

    private async Task FlushEventsAsync(ServiceConfig config)
    {
        // the batch kept after a failed upload first; check the size before taking an event out of
        // the queue (the other order dropped one event with every full batch)
        var batch = _pendingBatch ?? new List<object>();
        _pendingBatch = null;
        int count = batch.Count;
        while (count < MaxBatchSize && _eventQueue.TryDequeue(out var evt)) { batch.Add(evt); count++; }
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
                _logger.LogWarning("Failed to flush service events: {Status} - {Count} events dropped", resp.StatusCode, batch.Count);
        }
        catch (Exception ex)
        {
            if (AgentHttp.IsTransient(ex)) _pendingBatch = batch;
            if (!UploadProblems.Report(ex)) _logger.LogWarning(ex, "Error flushing service events - {Count} events dropped", batch.Count);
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
                ["metadata"] = new { sensor = "service_changes", queue_depth = _eventQueue.Count, drop_count = _droppedCount, tracked_services = _serviceSnapshot.Count }
            };
            var payload = JsonSerializer.Serialize(new { events = new[] { health } });
            await client.PostAsync(
                $"{config.InventoryApiUrl.TrimEnd('/')}/api/v1/ingest/events/normalized",
                new StringContent(payload, System.Text.Encoding.UTF8, "application/json"));
        }
        catch { }
    }

    private async Task<bool?> FetchSensorEnabledAsync(ServiceConfig config, string sensorName)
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
            if (policy.TryGetProperty("sensors", out var sensors) && sensors.TryGetProperty(sensorName, out var val))
                return val.GetBoolean();
            return null;
        }
        catch { return null; }
    }
}
