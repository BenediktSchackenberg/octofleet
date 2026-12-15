using System.Diagnostics.Eventing.Reader;
using System;
using System.Collections.Generic;
using System.Net.Http;
using System.Net.NetworkInformation;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using OctofleetAgent.Service.Inventory;

namespace OctofleetAgent.Service;

/// <summary>
/// Background service that periodically sends live monitoring data to the backend.
/// Runs every 5 seconds to push process and metrics data.
/// </summary>
public class LiveDataPoller : BackgroundService
{
    private readonly ILogger<LiveDataPoller> _logger;
    private readonly ServiceConfig _config;
    private readonly HttpClient _httpClient;
    private readonly ConnectionProblems _problems;
    private readonly ProcessCollector _processCollector;
    private readonly string _nodeId;
    
    // Network rate calculation cache
    private Dictionary<string, (long rxBytes, long txBytes, DateTime time)> _lastNetworkStats = new();

    private const int PollIntervalSeconds = 5;

    // What the server answered last: someone watches the live view (send everything every 5 s), else only
    // the performance data at the node's interval (monitoring profile, fleet default, 5 min). An older
    // server answers neither: everything every 5 s, as before.
    private bool _serverPaces;
    private bool _watched;
    private TimeSpan _interval = TimeSpan.FromSeconds(PollIntervalSeconds);
    // CPU and memory are sampled every few seconds between reports (two system calls, no WMI); a report
    // carries their average and maximum, so a spike between two reports still shows in the history
    private const int SampleSeconds = 5;
    private readonly SystemSampler _sampler = new();
    private readonly MetricWindow _cpuWindow = new();
    private readonly MetricWindow _memoryWindow = new();
    // The live view's Windows event log entries, read at most every EventLogCacheSeconds
    private const int EventLogCacheSeconds = 30;
    private List<object> _eventLogCache = new();
    private DateTime _eventLogCacheTime = DateTime.MinValue;

    public LiveDataPoller(ILogger<LiveDataPoller> logger, ServiceConfig config)
    {
        _logger = logger;
        _config = config;
        _httpClient = AgentHttp.Create(TimeSpan.FromSeconds(10));
        _problems = new ConnectionProblems(logger, "Live data push");
        _processCollector = new ProcessCollector(logger);
        _nodeId = Environment.MachineName.ToUpperInvariant(); // Same as inventory reports
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        _logger.LogInformation("LiveDataPoller started for node {NodeId}, polling every {Interval}s", _nodeId, PollIntervalSeconds);

        // Wait for inventory config to be ready (not gateway)
        while (!stoppingToken.IsCancellationRequested)
        {
            var config = ServiceConfig.Load();
            if (!string.IsNullOrEmpty(config.InventoryApiUrl) && !string.IsNullOrEmpty(config.InventoryApiKey))
                break;
            await Task.Delay(1000, stoppingToken);
        }

        // The agent routes require the agent key
        _httpClient.DefaultRequestHeaders.Remove("X-API-Key");
        _httpClient.DefaultRequestHeaders.Add("X-API-Key", ServiceConfig.Load().InventoryApiKey);

        // Initial delay
        _ = SampleAsync(stoppingToken);
        await Task.Delay(TimeSpan.FromSeconds(10), stoppingToken);

        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                await PushLiveData(stoppingToken);
                _problems.Success();
            }
            catch (Exception ex) when (!stoppingToken.IsCancellationRequested)
            {
                if (!_problems.Report(ex, stoppingToken))
                    _logger.LogWarning(ex, "Error pushing live data");
            }

            // The next push: at once when the live view is opened (long-poll), else after the interval the
            // server gave (5 s while watched); longer while the server is not reachable
            if (await AgentWake.WaitAsync("live", _problems.Delay(_interval, TimeSpan.FromMinutes(1)), stoppingToken))
                _watched = true;
        }
    }

    /// <summary>CPU and memory every SampleSeconds into the windows the next report takes; never throws</summary>
    private async Task SampleAsync(CancellationToken ct)
    {
        _sampler.CpuPercent();   // the first reading only starts the interval
        while (!ct.IsCancellationRequested)
        {
            try
            {
                await Task.Delay(TimeSpan.FromSeconds(SampleSeconds), ct);
                if (_sampler.CpuPercent() is double cpu) _cpuWindow.Add(cpu);
                if (SystemSampler.MemoryPercent() is double memory) _memoryWindow.Add(memory);
            }
            catch (OperationCanceledException) when (ct.IsCancellationRequested)
            {
                return;
            }
            catch (Exception ex)
            {
                _logger.LogDebug(ex, "Could not sample CPU and memory");
            }
        }
    }

    private async Task PushLiveData(CancellationToken ct)
    {
        var config = ServiceConfig.Load();
        if (string.IsNullOrEmpty(config.InventoryApiUrl))
        {
            return;
        }

        // Everything while someone watches (or the server does not pace the agent); else only the
        // performance data the history needs - no process list, no logs
        var full = _watched || !_serverPaces;
        var processes = full ? _processCollector.GetTopProcesses(20) : new List<ProcessCollector.ProcessInfo>();

        // CPU and memory: average and maximum of the samples since the last report; without samples yet
        // (the first report after a start) one reading now
        double cpu = 0, memory = 0, disk = 0;
        double? cpuMax = null, memoryMax = null;
        var samples = 0;
        if (_cpuWindow.TakeAndReset() is { } cpuWindow)
        {
            cpu = Math.Round(cpuWindow.Avg, 1);
            cpuMax = Math.Round(cpuWindow.Max, 1);
            samples = cpuWindow.Count;
        }
        else if (_sampler.CpuPercent() is double cpuNow)
        {
            cpu = Math.Round(cpuNow, 1);
        }
        if (_memoryWindow.TakeAndReset() is { } memoryWindow)
        {
            memory = Math.Round(memoryWindow.Avg, 1);
            memoryMax = Math.Round(memoryWindow.Max, 1);
        }
        else if (SystemSampler.MemoryPercent() is double memoryNow)
        {
            memory = Math.Round(memoryNow, 1);
        }
        // per logical processor (0, 1, ...) and memory details for the live view's Overview - by WMI, so
        // only while someone watches
        var cpuCores = new SortedDictionary<int, double>();
        Dictionary<string, double>? memoryDetails = null;
        try
        {
          if (full)
          {
            // every logical processor in one query
            var cpuQuery = "SELECT Name, PercentProcessorTime FROM Win32_PerfFormattedData_PerfOS_Processor";
            using var cpuSearcher = new System.Management.ManagementObjectSearcher(cpuQuery);
            foreach (System.Management.ManagementObject obj in cpuSearcher.Get())
            {
                var name = obj["Name"]?.ToString();
                var value = Convert.ToDouble(obj["PercentProcessorTime"]);
                if (int.TryParse(name, out var index)) cpuCores[index] = value;
            }

            // Memory via WMI (sizes in KB): in use, and the commit charge against its limit
            var memQuery = "SELECT TotalVisibleMemorySize, FreePhysicalMemory, TotalVirtualMemorySize, FreeVirtualMemory FROM Win32_OperatingSystem";
            using var searcher = new System.Management.ManagementObjectSearcher(memQuery);
            foreach (System.Management.ManagementObject obj in searcher.Get())
            {
                var total = Convert.ToDouble(obj["TotalVisibleMemorySize"]);
                var free = Convert.ToDouble(obj["FreePhysicalMemory"]);
                var commitLimit = Convert.ToDouble(obj["TotalVirtualMemorySize"]);
                var commitFree = Convert.ToDouble(obj["FreeVirtualMemory"]);
                memoryDetails = new Dictionary<string, double>
                {
                    ["totalMb"] = Math.Round(total / 1024, 0),
                    ["availableMb"] = Math.Round(free / 1024, 0),
                    ["committedMb"] = Math.Round((commitLimit - commitFree) / 1024, 0),
                    ["commitLimitMb"] = Math.Round(commitLimit / 1024, 0),
                };
            }
            // File cache (system cache and standby list, as "Cached" in Task Manager)
            if (memoryDetails != null)
            {
                using var cacheSearcher = new System.Management.ManagementObjectSearcher(
                    "SELECT CacheBytes, StandbyCacheCoreBytes, StandbyCacheNormalPriorityBytes, StandbyCacheReserveBytes FROM Win32_PerfFormattedData_PerfOS_Memory");
                foreach (System.Management.ManagementObject obj in cacheSearcher.Get())
                {
                    double bytes = 0;
                    foreach (var field in new[] { "CacheBytes", "StandbyCacheCoreBytes", "StandbyCacheNormalPriorityBytes", "StandbyCacheReserveBytes" })
                        bytes += Convert.ToDouble(obj[field] ?? 0);
                    memoryDetails["cacheMb"] = Math.Round(bytes / (1024 * 1024), 0);
                }
            }
          }
            // Disk (C:)
            var drive = new System.IO.DriveInfo("C");
            if (drive.IsReady)
            {
                disk = Math.Round(((drive.TotalSize - drive.AvailableFreeSpace) / (double)drive.TotalSize) * 100, 1);
            }
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Could not get system metrics");
        }

        // Get network interface stats
        var networkInterfaces = new List<object>();
        try
        {
            var now = DateTime.UtcNow;
            foreach (var nic in NetworkInterface.GetAllNetworkInterfaces())
            {
                if (nic.NetworkInterfaceType == NetworkInterfaceType.Loopback) continue;
                if (nic.OperationalStatus != OperationalStatus.Up && 
                    nic.OperationalStatus != OperationalStatus.Down) continue;

                var stats = nic.GetIPv4Statistics();
                var rxBytes = stats.BytesReceived;
                var txBytes = stats.BytesSent;
                
                double rxBytesPerSec = 0, txBytesPerSec = 0;
                
                if (_lastNetworkStats.TryGetValue(nic.Name, out var last))
                {
                    var elapsed = (now - last.time).TotalSeconds;
                    if (elapsed > 0)
                    {
                        rxBytesPerSec = (rxBytes - last.rxBytes) / elapsed;
                        txBytesPerSec = (txBytes - last.txBytes) / elapsed;
                    }
                }
                _lastNetworkStats[nic.Name] = (rxBytes, txBytes, now);

                networkInterfaces.Add(new
                {
                    name = nic.Name,
                    description = nic.Description,
                    linkUp = nic.OperationalStatus == OperationalStatus.Up,
                    speedMbps = nic.Speed / 1_000_000,
                    rxBytesPerSec = Math.Round(rxBytesPerSec, 0),
                    txBytesPerSec = Math.Round(txBytesPerSec, 0),
                    rxTotalMb = Math.Round(rxBytes / (1024.0 * 1024.0), 1),
                    txTotalMb = Math.Round(txBytes / (1024.0 * 1024.0), 1)
                });
            }
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Could not get network stats");
        }

        // Get agent service logs (Agent.log, else the Application event log) - only while watched
        var agentLogs = new List<object>();
        try
        {
            if (full) agentLogs = GetAgentServiceLogs(50);
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Could not get agent logs");
        }
        
        // Get Windows Event Logs (System, Security, Application)
        var eventLogs = new List<object>();
        try
        {
            if (full)
            {
                if ((DateTime.UtcNow - _eventLogCacheTime).TotalSeconds >= EventLogCacheSeconds)
                {
                    _eventLogCache = GetWindowsEventLogs(50);
                    _eventLogCacheTime = DateTime.UtcNow;
                }
                eventLogs = _eventLogCache;
            }
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Could not get Windows event logs");
        }

        var payload = new
        {
            nodeId = _nodeId,
            timestamp = DateTime.UtcNow.ToString("o"),
            metrics = new
            {
                cpuPercent = cpu,
                memoryPercent = memory,
                diskPercent = disk,
                // the peaks of the samples since the last report (null: no samples yet), and how many
                cpuMaxPercent = cpuMax,
                memoryMaxPercent = memoryMax,
                samples,
                cpuCores = cpuCores.Values.ToList(),
                memoryDetails
            },
            processes = processes.ConvertAll(p => new
            {
                name = p.Name,
                pid = p.Pid,
                cpuPercent = p.CpuPercent,
                memoryMb = p.MemoryMb,
                userName = p.UserName,
                threadCount = p.ThreadCount,
                // which one of several svchost (or any process) it is
                commandLine = p.CommandLine,
                services = p.Services
            }),
            network = networkInterfaces,
            agentLogs = agentLogs,
            eventLogs = eventLogs,
            // for the console's reboot dialog; null when Windows does not answer
            loggedOnUsers = LoggedOnUsers.Get(),
            userProfiles = WindowsUserProfiles.Get()
        };

        var json = JsonSerializer.Serialize(payload);
        var content = new StringContent(json, Encoding.UTF8, "application/json");
        var baseUrl = config.InventoryApiUrl.TrimEnd('/');

        // Track stats
        ConsoleUI.AddBytesSent(Encoding.UTF8.GetByteCount(json));
        
        var response = await _httpClient.PostAsync($"{baseUrl}/api/v1/live-data", content, ct);
        
        if (response.IsSuccessStatusCode)
        {
            ConsoleUI.LastLiveDataPush = DateTime.Now;
            ConsoleUI.InventoryApiConnected = true;
            if (_unknownNode)
            {
                _unknownNode = false;
                _logger.LogInformation("The server knows node {NodeId} again - live data resumed", _nodeId);
            }
            ApplyPacing(await response.Content.ReadAsStringAsync(ct));
            _logger.LogDebug("Pushed live data: {ProcessCount} processes, Mem={Mem}%, Disk={Disk}%", 
                processes.Count, memory, disk);
        }
        else if (response.StatusCode == System.Net.HttpStatusCode.NotFound)
        {
            // The server does not know this node (removed, re-registering, or the server's node list was
            // just replaced): expected for a while, not an error. Said once; the pushes slow down to
            // UnknownNodeDelay until the server knows the node again.
            ConsoleUI.InventoryApiConnected = true;
            if (!_unknownNode)
                _logger.LogInformation("The server does not know node {NodeId} (live data answered 404: removed or not registered yet) - " +
                                       "pausing live data, trying again every {Minutes} min", _nodeId, (int)UnknownNodeDelay.TotalMinutes);
            _unknownNode = true;
            _interval = UnknownNodeDelay;
        }
        else
        {
            ConsoleUI.AddError();
            _logger.LogWarning("Failed to push live data: {Status}", response.StatusCode);
        }
    }

    /// <summary>The server answered 404 for this node: pushes slow down until it knows the node again</summary>
    private bool _unknownNode;
    private static readonly TimeSpan UnknownNodeDelay = TimeSpan.FromMinutes(5);

    /// <summary>The server's answer says when to come back: {"watched": true|false, "intervalSeconds": n}.
    /// An answer without them (an older server) keeps the old pace: everything every 5 s.</summary>
    private void ApplyPacing(string body)
    {
        try
        {
            using var doc = JsonDocument.Parse(body);
            var root = doc.RootElement;
            // Settings -> Failover clusters: Off stops the detailed cluster inventory (the membership check stays)
            if (OctofleetAgent.Service.Cluster.ClusterDetailSwitch.Apply(root) is { } clusterDetail)
                _logger.LogInformation(clusterDetail
                    ? "Failover cluster details: on (the server's setting) - read with the next system inventory"
                    : "Failover cluster details: off (the server's setting) - only the membership is read");
            if (root.TryGetProperty("intervalSeconds", out var seconds) && seconds.TryGetInt32(out var value)
                && root.TryGetProperty("watched", out var watched)
                && (watched.ValueKind == JsonValueKind.True || watched.ValueKind == JsonValueKind.False))
            {
                var wasWatched = _watched;
                _serverPaces = true;
                _watched = watched.GetBoolean();
                _interval = TimeSpan.FromSeconds(Math.Clamp(value, PollIntervalSeconds, 3600));
                if (wasWatched != _watched)
                    _logger.LogInformation(_watched
                        ? "Live view opened: sending everything every {Seconds} s"
                        : "Live view closed: sending performance data every {Seconds} s", (int)_interval.TotalSeconds);
                return;
            }
        }
        catch (JsonException)
        {
            // not JSON: as an older server
        }
        _serverPaces = false;
        _interval = TimeSpan.FromSeconds(PollIntervalSeconds);
    }

    /// <summary>
    /// Get recent agent service logs from Windows Event Log.
    /// </summary>
    private List<object> GetAgentServiceLogs(int maxEntries)
    {
        var logs = new List<object>();

        // Agent.log: every warning and error of all components and the Agent component's information
        try
        {
            foreach (var line in AgentLogTail.Read(Path.Combine(AgentLogs.Folder, "Agent.log"), maxEntries))
            {
                logs.Add(new
                {
                    timestamp = line.Time.UtcDateTime.ToString("o"),
                    level = line.Level,
                    source = line.Component,
                    message = line.Message
                });
            }
            if (logs.Count > 0) return logs;
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Could not read Agent.log");
        }

        // Fallback: the service's start and stop entries in the Application event log - read newest first and
        // only the last day's entries, not the whole log (its source name varies, so it is matched here)
        try
        {
            var query = new EventLogQuery("Application", PathType.LogName,
                "*[System[TimeCreated[timediff(@SystemTime) <= 86400000]]]") { ReverseDirection = true };
            using var reader = new EventLogReader(query);
            var scanned = 0;
            while (logs.Count < maxEntries && scanned++ < 5000 && reader.ReadEvent() is { } record)
            {
                using (record)
                {
                    var source = record.ProviderName ?? "";
                    if (!source.Contains("Octofleet", StringComparison.OrdinalIgnoreCase)) continue;
                    var message = SafeDescription(record) ?? "";
                    logs.Add(new
                    {
                        timestamp = (record.TimeCreated ?? DateTime.Now).ToString("o"),
                        level = EventLogQueries.Level(record.Level, record.Keywords).LevelName,
                        source,
                        message = message.Length > 500 ? message.Substring(0, 500) + "..." : message,
                        eventId = record.Id
                    });
                }
            }
        }
        catch (UnauthorizedAccessException)
        {
            _logger.LogDebug("No permission to read Application event log");
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Could not read agent logs from Event Log");
        }

        return logs;
    }
    
    /// <summary>
    /// Get recent Windows Event Log entries from System, Security, and Application logs.
    /// Focuses on Error and Warning events from the last 5 minutes.
    /// </summary>
    private List<object> GetWindowsEventLogs(int maxEntries)
    {
        var logs = new List<object>();
        var logNames = new[] { "System", "Application", "Security" };
        foreach (var logName in logNames)
        {
            try
            {
                // Windows filters: only the last 5 minutes' critical, errors and warnings (failure audits in
                // Security), newest first - not the whole log as EventLog.Entries read it
                var what = logName == "Security"
                    ? $"band(Keywords,{EventLogQueries.AuditFailure})"
                    : "(Level=1 or Level=2 or Level=3)";
                var query = new EventLogQuery(logName, PathType.LogName,
                    $"*[System[{what} and TimeCreated[timediff(@SystemTime) <= 300000]]]") { ReverseDirection = true };
                using var reader = new EventLogReader(query);
                var taken = 0;
                while (taken < maxEntries / logNames.Length && reader.ReadEvent() is { } record)
                {
                    using (record)
                    {
                        var message = SafeDescription(record) ?? "";
                        logs.Add(new
                        {
                            logName,
                            timestamp = (record.TimeCreated ?? DateTime.Now).ToString("o"),
                            level = EventLogQueries.Level(record.Level, record.Keywords).LevelName,
                            source = record.ProviderName,
                            eventId = record.Id,
                            message = message.Length > 500 ? message.Substring(0, 500) + "..." : message,
                            machineName = record.MachineName
                        });
                        taken++;
                    }
                }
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
        // newest first across the logs
        return logs.OrderByDescending(l => ((dynamic)l).timestamp).Take(maxEntries).ToList();
    }

    private static string? SafeDescription(EventRecord record)
    {
        try { return record.FormatDescription(); }
        catch { return null; }
    }
}
