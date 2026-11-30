using System.Collections.Concurrent;
using System.Diagnostics.Eventing.Reader;
using System.Management;
using System.Security.Principal;
using System.Text.Json;

namespace OctofleetAgent.Service.Security;

/// <summary>
/// Monitors process creation and termination without polling. The source, chosen at start and checked
/// every hour (<see cref="Source"/>):
/// - "audit4688": Windows audits process creation with the command line (Security event 4688): a Security
///   log subscription, new entries only. Windows writes the command line when the process starts, so
///   processes that live less than a second have it too.
/// - "processTrace": otherwise the kernel's process start trace (Win32_ProcessStartTrace); command line and
///   path are read from the process (NativeProcess) - WMI delivers the traces about a second late, so a
///   process that has ended by then has only its name.
/// - "wmi": neither available - the old WMI instance events, polled every 10 s.
/// Ends always come from the kernel's stop trace (Win32_ProcessStopTrace), with the details of the start.
/// Starts from 4688 carry that event ID; processes the agent started (and theirs) are marked as such
/// (<see cref="ProcessOrigin"/>).
/// It used __InstanceCreationEvent/__InstanceDeletionEvent WITHIN 1 on Win32_Process, which made WMI list
/// all processes twice a second on every server. Skips known noisy processes.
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
    private sealed record ProcessDetails(string Name, string? CommandLine, string? Path, string? User, int ParentPid, bool ByAgent);
    private static readonly int AgentPid = Environment.ProcessId;
    private EventLogWatcher? _auditWatcher;
    private volatile bool _auditBroken;
    private DateTime _avoidAuditUntil = DateTime.MinValue;
    private static readonly TimeSpan SourceCheckInterval = TimeSpan.FromHours(1);
    private readonly ConcurrentDictionary<string, string?> _accounts = new();
    private static readonly EventLogPropertySelector Audit4688 = new(new[]
    {
        "Event/EventData/Data[@Name='NewProcessId']",
        "Event/EventData/Data[@Name='NewProcessName']",
        "Event/EventData/Data[@Name='ProcessId']",
        "Event/EventData/Data[@Name='CommandLine']",
        "Event/EventData/Data[@Name='SubjectUserSid']",
        "Event/EventData/Data[@Name='TargetUserSid']",
    });

    /// <summary>Where process starts come from: "audit4688", "processTrace", "wmi"; null while off. Kept in
    /// AuditPolicy, which the security inventory reports (node page, Security tab).</summary>
    public static string? Source
    {
        get => AuditPolicy.ProcessMonitorSource;
        private set => AuditPolicy.ProcessMonitorSource = value;
    }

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

        StartBestSource();
        if (Source == null)
        {
            _logger.LogWarning("Process Monitor disabled: no process events available.");
            return;
        }

        var lastHealth = DateTime.UtcNow;
        var lastSourceCheck = DateTime.UtcNow;
        while (!stoppingToken.IsCancellationRequested)
        {
            await Task.Delay(FlushIntervalMs, stoppingToken);

            if (_auditBroken)
            {
                // the Security log subscription broke: the traces until the next check
                _auditBroken = false;
                _avoidAuditUntil = DateTime.UtcNow + SourceCheckInterval;
                StopWatchers();
                StartBestSource();
            }
            else if (DateTime.UtcNow - lastSourceCheck >= SourceCheckInterval)
            {
                // the audit policy may have changed (a GPO): switch when the best source is another
                lastSourceCheck = DateTime.UtcNow;
                if (WantAudit() != (Source == "audit4688"))
                {
                    StopWatchers();
                    StartBestSource();
                }
            }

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
        Source = null;
    }

    private bool WantAudit() =>
        DateTime.UtcNow >= _avoidAuditUntil && AuditPolicy.ProcessCreationAudited() == true && AuditPolicy.CommandLineIncluded() == true;

    /// <summary>4688 when Windows audits process creation with the command line, else the kernel traces,
    /// else the WMI instance events; sets <see cref="Source"/></summary>
    private void StartBestSource()
    {
        if (WantAudit() && StartAuditWatcher())
        {
            StartStopTrace();
            Source = "audit4688";
            _logger.LogInformation("Process Monitor Collector active (Security event 4688 with command line; ends by the process trace).");
            return;
        }
        StopWatchers();
        if (StartTraceWatchers())
        {
            Source = "processTrace";
            return;
        }
        StopWatchers();
        if (StartWmiWatchers())
        {
            Source = "wmi";
            return;
        }
        StopWatchers();
        Source = null;
    }

    private bool StartAuditWatcher()
    {
        try
        {
            var query = new EventLogQuery("Security", PathType.LogName, "*[System[EventID=4688]]");
            _auditWatcher = new EventLogWatcher(query);
            _auditWatcher.EventRecordWritten += (_, e) => OnAudit4688(e);
            _auditWatcher.Enabled = true;
            return true;
        }
        catch (Exception ex)
        {
            _logger.LogWarning("Process Monitor: no subscription to Security event 4688 ({Error}); using the process traces", ex.Message);
            try { _auditWatcher?.Dispose(); } catch { /* not started */ }
            _auditWatcher = null;
            return false;
        }
    }

    /// <summary>Only the stop trace (with 4688 for the starts); ends without it are not reported</summary>
    private void StartStopTrace()
    {
        try
        {
            _deleteWatcher = new ManagementEventWatcher(new WqlEventQuery("SELECT * FROM Win32_ProcessStopTrace"));
            _deleteWatcher.EventArrived += (s, e) => OnTraceStop(e);
            _deleteWatcher.Start();
        }
        catch (Exception ex)
        {
            _logger.LogWarning("Process Monitor: no process stop trace ({Error}); process ends are not reported", ex.Message);
            try { _deleteWatcher?.Dispose(); } catch { /* not started */ }
            _deleteWatcher = null;
        }
    }

    private bool StartWmiWatchers()
    {
        try
        {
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
            return true;
        }
        catch (Exception ex)
        {
            _logger.LogWarning(ex, "Failed to start WMI process watchers.");
            return false;
        }
    }

    /// <summary>Runs on the event log's thread: never throws</summary>
    private void OnAudit4688(EventRecordWrittenEventArgs e)
    {
        try
        {
            if (e.EventException != null)
            {
                _logger.LogWarning("Process Monitor: the Security event 4688 subscription failed ({Error})", e.EventException.Message);
                _auditBroken = true;
                return;
            }
            using var record = e.EventRecord as EventLogRecord;
            if (record == null) return;
            var values = record.GetPropertyValues(Audit4688);
            var path = values.Count > 1 ? values[1] as string : null;
            var name = string.IsNullOrEmpty(path) ? "" : System.IO.Path.GetFileName(path);
            if (NoisyProcesses.Contains(System.IO.Path.GetFileNameWithoutExtension(name))) return;
            var pid = ToUInt(values.Count > 0 ? values[0] : null);
            var parentPid = (int)ToUInt(values.Count > 2 ? values[2] : null);
            var commandLine = values.Count > 3 && values[3] is string cl && cl.Length > 0 ? cl : null;
            // the account the process runs as (TargetUserSid since Windows 10), else its creator
            var target = values.Count > 5 ? values[5] as SecurityIdentifier : null;
            var sid = target != null && target.Value != "S-1-0-0" ? target : values.Count > 4 ? values[4] as SecurityIdentifier : null;
            var user = Account(sid);
            var byAgent = StartedByAgent(parentPid);
            if (_running.Count < MaxRunning)
                _running[pid] = new ProcessDetails(name, commandLine, path, user, parentPid, byAgent);
            Enqueue("process.create", name, (int)pid, parentPid, commandLine, path, user,
                ProcessOrigin.Metadata(ProcessOrigin.ProcessCreationEventId, byAgent));
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Error processing Security event 4688");
        }
    }

    private static uint ToUInt(object? value) => value switch
    {
        ulong u => (uint)u,
        long l => (uint)l,
        uint u32 => u32,
        int i => (uint)i,
        IntPtr p => (uint)p.ToInt64(),
        UIntPtr up => (uint)up.ToUInt64(),
        string text when text.StartsWith("0x", StringComparison.OrdinalIgnoreCase) && uint.TryParse(text[2..], System.Globalization.NumberStyles.HexNumber, null, out var hex) => hex,
        string text when uint.TryParse(text, out var number) => number,
        _ => 0,
    };

    /// <summary>The account name of a SID (cached: few accounts start processes), else the SID</summary>
    private string? Account(SecurityIdentifier? sid)
    {
        if (sid == null) return null;
        return _accounts.GetOrAdd(sid.Value, _ =>
        {
            try
            {
                var account = sid.Translate(typeof(NTAccount)).Value;
                var slash = account.IndexOf('\\');
                return slash >= 0 ? account[(slash + 1)..] : account;
            }
            catch
            {
                return sid.Value;
            }
        });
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
        try
        {
            if (_auditWatcher != null) { _auditWatcher.Enabled = false; _auditWatcher.Dispose(); }
        }
        catch { /* stopping */ }
        _auditWatcher = null;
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
            var byAgent = StartedByAgent(parentPid);
            if (_running.Count < MaxRunning)
                _running[pid] = new ProcessDetails(name, commandLine, path, user, parentPid, byAgent);
            Enqueue("process.create", name, (int)pid, parentPid, commandLine, path, user, ProcessOrigin.Metadata(null, byAgent));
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
                started?.CommandLine, started?.Path, started?.User ?? UserFromSid(ev["Sid"] as byte[]),
                ProcessOrigin.Metadata(null, started?.ByAgent == true));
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
    /// <summary>Started by the agent or by a process it started (see <see cref="ProcessOrigin"/>)</summary>
    private bool StartedByAgent(int parentPid) =>
        ProcessOrigin.StartedByAgent(parentPid, AgentPid, p => _running.TryGetValue((uint)p, out var parent) && parent.ByAgent);

    private void Enqueue(string eventType, string name, int pid, int parentPid, string? commandLine, string? path, string? user,
        Dictionary<string, object?> metadata)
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
            ["metadata"] = metadata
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
                ["metadata"] = new { sensor = "process_monitor", source = Source, queue_depth = _eventQueue.Count, drop_count = _droppedCount }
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
