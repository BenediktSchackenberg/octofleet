using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Management;
using Microsoft.Extensions.Logging;

namespace OctofleetAgent.Service.Inventory;

/// <summary>
/// Collects running process information for live monitoring.
/// </summary>
public class ProcessCollector
{
    private readonly ILogger _logger;
    private Dictionary<int, (DateTime StartTime, TimeSpan LastCpu)> _processCache = new();

    public ProcessCollector(ILogger logger)
    {
        _logger = logger;
    }

    public class ProcessInfo
    {
        public string Name { get; set; } = "";
        public int Pid { get; set; }
        public double CpuPercent { get; set; }
        public double MemoryMb { get; set; }
        public string? UserName { get; set; }
        public int ThreadCount { get; set; }
        /// <summary>The command line (which one of several svchost it is); null when Windows does not give it.</summary>
        public string? CommandLine { get; set; }
        /// <summary>The running services the process hosts (svchost: Dnscache, LanmanWorkstation, ...); null when none.</summary>
        public List<string>? Services { get; set; }
        public DateTime? StartTime { get; set; }
    }

    /// <summary>
    /// Gets top processes sorted by CPU usage.
    /// </summary>
    public List<ProcessInfo> GetTopProcesses(int count = 20)
    {
        var result = new List<ProcessInfo>();
        var newCache = new Dictionary<int, (DateTime, TimeSpan)>();

        try
        {
            var processes = Process.GetProcesses();
            var processInfos = new List<(Process Process, double Cpu, double Memory)>();

            foreach (var proc in processes)
            {
                try
                {
                    var pid = proc.Id;
                    var now = DateTime.UtcNow;
                    var currentCpu = proc.TotalProcessorTime;

                    double cpuPercent = 0;
                    if (_processCache.TryGetValue(pid, out var cached))
                    {
                        var elapsed = (now - cached.StartTime).TotalMilliseconds;
                        if (elapsed > 0)
                        {
                            var cpuUsed = (currentCpu - cached.LastCpu).TotalMilliseconds;
                            cpuPercent = (cpuUsed / elapsed) * 100 / Environment.ProcessorCount;
                        }
                    }

                    newCache[pid] = (now, currentCpu);

                    var memoryMb = proc.WorkingSet64 / (1024.0 * 1024.0);
                    processInfos.Add((proc, cpuPercent, memoryMb));
                }
                catch
                {
                    // Skip processes we can't access
                }
            }

            // Sort by CPU, take top N
            var topProcesses = processInfos
                .OrderByDescending(p => p.Cpu)
                .ThenByDescending(p => p.Memory)
                .Take(count)
                .ToList();

            foreach (var (proc, cpu, memory) in topProcesses)
            {
                try
                {
                    var info = new ProcessInfo
                    {
                        Name = proc.ProcessName,
                        Pid = proc.Id,
                        CpuPercent = Math.Round(cpu, 2),
                        MemoryMb = Math.Round(memory, 1),
                        ThreadCount = proc.Threads.Count
                    };

                    try
                    {
                        info.StartTime = proc.StartTime;
                    }
                    catch { }

                    // Owner and command line via WMI, one object per process (expensive, only for top processes)
                    try
                    {
                        (info.UserName, info.CommandLine) = GetProcessDetails(proc.Id);
                    }
                    catch { }

                    result.Add(info);
                }
                catch
                {
                    // Skip
                }
            }

            // The services each listed process hosts: one query, only when a service host is listed
            if (result.Any(p => p.Name.Equals("svchost", StringComparison.OrdinalIgnoreCase)))
            {
                try
                {
                    var services = GetRunningServicesByPid();
                    foreach (var info in result)
                        if (services.TryGetValue(info.Pid, out var names)) info.Services = names;
                }
                catch { }
            }

            // Update cache
            _processCache = newCache;

            // Cleanup disposed processes
            foreach (var proc in processes)
            {
                try { proc.Dispose(); } catch { }
            }
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Error collecting process information");
        }

        return result;
    }

    private (string? Owner, string? CommandLine) GetProcessDetails(int processId)
    {
        string? owner = null, commandLine = null;
        try
        {
            var query = $"SELECT * FROM Win32_Process WHERE ProcessId = {processId}";
            using var searcher = Wmi.Searcher(query);
            foreach (ManagementObject obj in searcher.Get())
            {
                commandLine = obj["CommandLine"]?.ToString();
                var outParams = new object[2];
                obj.InvokeMethod("GetOwner", outParams);
                var user = outParams[0]?.ToString();
                var domain = outParams[1]?.ToString();
                if (!string.IsNullOrEmpty(user))
                {
                    owner = string.IsNullOrEmpty(domain) ? user : $"{domain}\\{user}";
                }
            }
        }
        catch
        {
            // WMI access failed
        }
        return (owner, string.IsNullOrWhiteSpace(commandLine) ? null : commandLine.Trim());
    }

    /// <summary>Running services by the process that hosts them, names sorted.</summary>
    private static Dictionary<int, List<string>> GetRunningServicesByPid()
    {
        var byPid = new Dictionary<int, List<string>>();
        using var searcher = Wmi.Searcher("SELECT Name, ProcessId FROM Win32_Service WHERE State = 'Running'");
        foreach (ManagementObject obj in searcher.Get())
        {
            var pid = Convert.ToInt32(obj["ProcessId"] ?? 0);
            var name = obj["Name"]?.ToString();
            if (pid == 0 || string.IsNullOrEmpty(name)) continue;
            if (!byPid.TryGetValue(pid, out var names)) byPid[pid] = names = new List<string>();
            names.Add(name);
        }
        foreach (var names in byPid.Values) names.Sort(StringComparer.OrdinalIgnoreCase);
        return byPid;
    }

    /// <summary>
    /// Gets basic system metrics.
    /// </summary>
    public (double CpuPercent, double MemoryPercent, double DiskPercent) GetSystemMetrics()
    {
        double cpu = 0, memory = 0, disk = 0;

        try
        {
            // Memory via WMI
            var query = "SELECT * FROM Win32_OperatingSystem";
            using var searcher = Wmi.Searcher(query);
            foreach (ManagementObject obj in searcher.Get())
            {
                var total = Convert.ToDouble(obj["TotalVisibleMemorySize"]);
                var free = Convert.ToDouble(obj["FreePhysicalMemory"]);
                memory = ((total - free) / total) * 100;
            }
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Could not get memory metrics");
        }

        try
        {
            // Disk (C:)
            var drive = new System.IO.DriveInfo("C");
            if (drive.IsReady)
            {
                disk = ((drive.TotalSize - drive.AvailableFreeSpace) / (double)drive.TotalSize) * 100;
            }
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Could not get disk metrics");
        }

        // CPU - calculate from total process CPU time (rough estimate)
        try
        {
            var processes = Process.GetProcesses();
            double totalCpu = 0;
            foreach (var proc in processes)
            {
                try
                {
                    // This is a rough approximation
                    if (_processCache.TryGetValue(proc.Id, out var cached))
                    {
                        var elapsed = (DateTime.UtcNow - cached.StartTime).TotalMilliseconds;
                        if (elapsed > 0)
                        {
                            var cpuUsed = (proc.TotalProcessorTime - cached.LastCpu).TotalMilliseconds;
                            totalCpu += (cpuUsed / elapsed) * 100;
                        }
                    }
                }
                catch { }
                finally { proc.Dispose(); }
            }
            cpu = totalCpu / Environment.ProcessorCount;
        }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "Could not get CPU metrics");
        }

        return (Math.Round(cpu, 1), Math.Round(memory, 1), Math.Round(disk, 1));
    }
}
