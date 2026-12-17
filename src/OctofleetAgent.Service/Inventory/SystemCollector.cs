using System.Management;
using Microsoft.Win32;

namespace OctofleetAgent.Service.Inventory;

#region DTOs
public class OsInfo
{
    public string? Name { get; set; }
    public string? Version { get; set; }
    public string? BuildNumber { get; set; }
    /// <summary>OS build with update revision as Microsoft shows it, e.g. "26100.33650".</summary>
    public string? Build { get; set; }
    public string? Architecture { get; set; }
    public string? InstallDate { get; set; }
    public string? LastBootTime { get; set; }
    public string? SystemDrive { get; set; }
    public string? WindowsDirectory { get; set; }
    public string? Locale { get; set; }
    public string? SerialNumber { get; set; }
    public string? RegisteredUser { get; set; }
    public string? Organization { get; set; }
    // E1-03: Domain/Workgroup info
    public string? ComputerName { get; set; }
    public string? Domain { get; set; }
    public string? Workgroup { get; set; }
    public string? DomainRole { get; set; }
    public bool IsDomainJoined { get; set; }
    // E1-04: Uptime info
    public double UptimeHours { get; set; }
    public string? UptimeFormatted { get; set; }
    // Agent version
    public string? AgentVersion { get; set; }
    /// <summary>What this agent can do (AgentCapabilities): the server gates features on it, not on the version.</summary>
    public IReadOnlyList<string>? AgentCapabilities { get; set; }
    public string? Error { get; set; }
}

public class LocalUserInfo
{
    public string? Name { get; set; }
    public string? FullName { get; set; }
    public string? Description { get; set; }
    public bool Disabled { get; set; }
    public bool PasswordRequired { get; set; }
    public bool PasswordExpires { get; set; }
    public string? Sid { get; set; }
    public string? Status { get; set; }
}

public class ServiceInfo
{
    public string? Name { get; set; }
    public string? DisplayName { get; set; }
    public string? State { get; set; }
    public string? StartMode { get; set; }
    public string? PathName { get; set; }
    public string? StartName { get; set; }
    public string? Description { get; set; }
}

public class ServiceResult
{
    public int Total { get; set; }
    public int Running { get; set; }
    public List<ServiceInfo> Services { get; set; } = new();
}

public class StartupItem
{
    public string? Name { get; set; }
    public string? Command { get; set; }
    public string? Source { get; set; }
    public string? User { get; set; }
    public string? Type { get; set; }
}

public class ShareInfo
{
    public string? Name { get; set; }
    public string? Path { get; set; }
    public string? Description { get; set; }
    public string? Type { get; set; }
}

public class PrinterInfo
{
    public string? Name { get; set; }
    public string? DriverName { get; set; }
    public string? PortName { get; set; }
    public bool IsDefault { get; set; }
    public bool IsNetwork { get; set; }
    public string? Status { get; set; }
}

public class EnvironmentVars
{
    public Dictionary<string, string> System { get; set; } = new();
    public Dictionary<string, string> User { get; set; } = new();
}

public class SystemResult
{
    public OsInfo Os { get; set; } = new();
    public List<LocalUserInfo> LocalUsers { get; set; } = new();
    public ServiceResult Services { get; set; } = new();
    public List<StartupItem> StartupItems { get; set; } = new();
    public object? ScheduledTasks { get; set; }
    public List<ShareInfo> Shares { get; set; } = new();
    public List<PrinterInfo> Printers { get; set; } = new();
    public EnvironmentVars EnvironmentVariables { get; set; } = new();
    /// <summary>How the agent was installed (MSI or script) and what deploys it - null when it could not be read</summary>
    public AgentInstallationInfo? AgentInstallation { get; set; }
    /// <summary>Failover cluster membership (member, state, name, nodes, s2d, error): Octofleet never restarts a cluster
    /// node; read with each system inventory (Cluster.ClusterProbe)</summary>
    public OctofleetAgent.Service.Cluster.ClusterReport? Cluster { get; set; }
}
#endregion

/// <summary>
/// Collects system information: Users, Services, Startup items, etc.
/// </summary>
public static class SystemCollector
{
    private static readonly Serilog.ILogger Log = Serilog.Log.ForContext(typeof(SystemCollector));

    public static async Task<SystemResult> CollectAsync()
    {
        return await Task.Run(() =>
        {
            return new SystemResult
            {
                Os = GetOsInfo(),
                LocalUsers = GetLocalUsers(),
                Services = GetServices(),
                StartupItems = GetStartupItems(),
                ScheduledTasks = GetScheduledTasks(),
                Shares = GetShares(),
                Printers = GetPrinters(),
                EnvironmentVariables = GetEnvironmentVariables(),
                AgentInstallation = DetectInstallation(),
                Cluster = ReadCluster()
            };
        });
    }

    /// <summary>The failover cluster membership; never fails the system inventory (null: not read - the server then
    /// looks at the services list for the cluster service)</summary>
    private static Cluster.ClusterReport? ReadCluster()
    {
        try
        {
            var membership = OctofleetAgent.Service.Cluster.ClusterProbe.Refresh();
            var report = membership.Report();
            report.Inventory = ReadClusterInventory(membership);
            if (report.Inventory != null)
                report.Local = ReadNodeLocal();
            return report;
        }
        catch (Exception ex)
        {
            Log.Debug("Failover cluster membership not read: {Error}", ex.Message);
            return null;
        }
    }

    /// <summary>The cluster's inventory (read-only, members only); never fails the membership report it goes with</summary>
    private static Cluster.ClusterInventoryReport? ReadClusterInventory(Cluster.ClusterMembership membership)
    {
        try
        {
            // Settings -> Failover clusters: Off (the membership above is always read; the restart guard uses it)
            if (!OctofleetAgent.Service.Cluster.ClusterDetailSwitch.Detail)
                return null;
            return OctofleetAgent.Service.Cluster.ClusterInventoryProbe.Read(membership);
        }
        catch (Exception ex)
        {
            Log.Warning("Failover cluster inventory not read: {Error}", ex.Message);
            return null;
        }
    }

    /// <summary>This node's memory, VMs and PowerShell lockdown values (cluster runs); never fails the inventory</summary>
    private static Cluster.NodeLocalReport? ReadNodeLocal()
    {
        try
        {
            return OctofleetAgent.Service.Cluster.ClusterInventoryProbe.ReadLocal();
        }
        catch (Exception ex)
        {
            Log.Warning("Cluster node values (memory, VMs) not read: {Error}", ex.Message);
            return null;
        }
    }

    /// <summary>How this agent was installed and what deploys it; never fails the system inventory</summary>
    private static AgentInstallationInfo? DetectInstallation()
    {
        try
        {
            var info = Inventory.AgentInstallation.Detect(new WindowsAgentInstallSource());
            // evaluated with the running version: an upgrade that brought it shows as succeeded at once, not
            // only after the updater's next check (which writes the state file)
            var state = MsiSelfUpdate.Evaluate(MsiSelfUpdate.ReadState(AutoUpdater.MsiStatePath), AutoUpdater.RunningVersion,
                info.MsiVersion, DateTime.UtcNow, File.ReadAllText);
            info.SelfUpdate = MsiSelfUpdate.Report(info, state);
            return info;
        }
        catch (Exception ex)
        {
            Log.Debug("Agent installation method not read: {Error}", ex.Message);
            return null;
        }
    }

    private static OsInfo GetOsInfo()
    {
        try
        {
            var result = new OsInfo();
            
            // Basic OS info
            using (var searcher = Wmi.Searcher("SELECT * FROM Win32_OperatingSystem"))
            {
                foreach (ManagementObject obj in searcher.Get())
                {
                    result.Name = obj["Caption"]?.ToString()?.Trim();
                    result.Version = obj["Version"]?.ToString();
                    result.BuildNumber = obj["BuildNumber"]?.ToString();
                    result.Architecture = obj["OSArchitecture"]?.ToString();
                    result.InstallDate = ParseWmiDate(obj["InstallDate"]?.ToString());
                    result.LastBootTime = ParseWmiDate(obj["LastBootUpTime"]?.ToString());
                    result.SystemDrive = obj["SystemDrive"]?.ToString();
                    result.WindowsDirectory = obj["WindowsDirectory"]?.ToString();
                    result.Locale = obj["Locale"]?.ToString();
                    result.SerialNumber = obj["SerialNumber"]?.ToString();
                    result.RegisteredUser = obj["RegisteredUser"]?.ToString();
                    result.Organization = obj["Organization"]?.ToString();
                    
                    // E1-04: Calculate uptime from LastBootUpTime
                    var lastBootStr = obj["LastBootUpTime"]?.ToString();
                    if (!string.IsNullOrEmpty(lastBootStr))
                    {
                        try
                        {
                            var lastBoot = ManagementDateTimeConverter.ToDateTime(lastBootStr);
                            var uptime = DateTime.Now - lastBoot;
                            result.UptimeHours = Math.Round(uptime.TotalHours, 2);
                            result.UptimeFormatted = FormatUptime(uptime);
                        }
                        catch (Exception ex)
                        {
                            Log.Debug("Uptime: LastBootUpTime {Value} not readable: {Error}", lastBootStr, ex.Message);
                        }
                    }
                    break;
                }
            }
            
            // WMI's BuildNumber lacks the update revision (UBR), which changes with every cumulative update.
            try
            {
                using var key = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion");
                var build = key?.GetValue("CurrentBuild")?.ToString() ?? result.BuildNumber;
                var ubr = key?.GetValue("UBR")?.ToString();
                // Without UBR the build says no more than BuildNumber; leave it unset so it cannot
                // replace a precise value (e.g. from a posture snapshot).
                result.Build = !string.IsNullOrEmpty(build) && !string.IsNullOrEmpty(ubr) ? $"{build}.{ubr}" : null;
            }
            catch (Exception ex)
            {
                Log.Debug("OS build revision (UBR) not readable: {Error}", ex.Message);
                result.Build = null;
            }

            // E1-03: Domain/Workgroup info from Win32_ComputerSystem
            using (var searcher = Wmi.Searcher("SELECT * FROM Win32_ComputerSystem"))
            {
                foreach (ManagementObject obj in searcher.Get())
                {
                    result.ComputerName = obj["Name"]?.ToString();
                    result.Domain = obj["Domain"]?.ToString();
                    result.Workgroup = obj["Workgroup"]?.ToString();
                    
                    var partOfDomain = obj["PartOfDomain"];
                    result.IsDomainJoined = partOfDomain != null && Convert.ToBoolean(partOfDomain);
                    
                    // DomainRole: 0=Standalone Workstation, 1=Member Workstation, 2=Standalone Server, 
                    // 3=Member Server, 4=Backup DC, 5=Primary DC
                    var domainRole = obj["DomainRole"];
                    result.DomainRole = domainRole != null ? GetDomainRoleString(Convert.ToInt32(domainRole)) : null;
                    break;
                }
            }
            
            // Agent version: X.Y.Z, or X.Y.Z.N for a local build
            result.AgentVersion = OctofleetAgent.Service.AgentVersion.Running;
            result.AgentCapabilities = OctofleetAgent.Service.AgentCapabilities.All;
            
            return result;
        }
        catch (Exception ex)
        {
            Log.Warning("OS query failed: {Error}", ex.Message);
            return new OsInfo { Error = ex.Message };
        }
    }
    
    private static string FormatUptime(TimeSpan uptime)
    {
        if (uptime.TotalDays >= 1)
            return $"{(int)uptime.TotalDays}d {uptime.Hours}h {uptime.Minutes}m";
        else if (uptime.TotalHours >= 1)
            return $"{(int)uptime.TotalHours}h {uptime.Minutes}m";
        else
            return $"{uptime.Minutes}m";
    }
    
    private static string GetDomainRoleString(int role)
    {
        return role switch
        {
            0 => "Standalone Workstation",
            1 => "Member Workstation",
            2 => "Standalone Server",
            3 => "Member Server",
            4 => "Backup Domain Controller",
            5 => "Primary Domain Controller",
            _ => $"Unknown ({role})"
        };
    }

    private static List<LocalUserInfo> GetLocalUsers()
    {
        var users = new List<LocalUserInfo>();

        try
        {
            using var searcher = Wmi.Searcher("SELECT * FROM Win32_UserAccount WHERE LocalAccount=True");

            foreach (ManagementObject obj in searcher.Get())
            {
                users.Add(new LocalUserInfo
                {
                    Name = obj["Name"]?.ToString(),
                    FullName = obj["FullName"]?.ToString(),
                    Description = obj["Description"]?.ToString(),
                    Disabled = Convert.ToBoolean(obj["Disabled"]),
                    PasswordRequired = Convert.ToBoolean(obj["PasswordRequired"]),
                    PasswordExpires = Convert.ToBoolean(obj["PasswordExpires"]),
                    Sid = obj["SID"]?.ToString(),
                    Status = obj["Status"]?.ToString()
                });
            }

            return users;
        }
        catch (Exception ex)
        {
            Log.Warning("Local users query failed: {Error}", ex.Message);
            return users;
        }
    }

    private static ServiceResult GetServices()
    {
        var result = new ServiceResult();

        try
        {
            using var searcher = Wmi.Searcher("SELECT * FROM Win32_Service");

            foreach (ManagementObject obj in searcher.Get())
            {
                result.Services.Add(new ServiceInfo
                {
                    Name = obj["Name"]?.ToString(),
                    DisplayName = obj["DisplayName"]?.ToString(),
                    State = obj["State"]?.ToString(),
                    StartMode = obj["StartMode"]?.ToString(),
                    PathName = obj["PathName"]?.ToString(),
                    StartName = obj["StartName"]?.ToString(),
                    Description = obj["Description"]?.ToString()
                });
            }

            result.Total = result.Services.Count;
            result.Running = result.Services.Count(s => s.State == "Running");
            result.Services = result.Services.OrderBy(s => s.DisplayName).ToList();

            return result;
        }
        catch (Exception ex)
        {
            Log.Warning("Services query (Win32_Service) failed: {Error}", ex.Message);
            return result;
        }
    }

    private static List<StartupItem> GetStartupItems()
    {
        var items = new List<StartupItem>();

        // Registry Run keys
        var runKeys = new[]
        {
            (RegistryHive.LocalMachine, @"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "HKLM"),
            (RegistryHive.LocalMachine, @"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", "HKLM (WOW64)"),
            (RegistryHive.CurrentUser, @"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "HKCU")
        };

        foreach (var (hive, path, source) in runKeys)
        {
            try
            {
                using var baseKey = RegistryKey.OpenBaseKey(hive, RegistryView.Default);
                using var key = baseKey.OpenSubKey(path);
                
                if (key == null) continue;

                foreach (var valueName in key.GetValueNames())
                {
                    var value = key.GetValue(valueName)?.ToString();
                    items.Add(new StartupItem
                    {
                        Name = valueName,
                        Command = value,
                        Source = source,
                        Type = "Registry"
                    });
                }
            }
            catch (Exception ex)
            {
                // Skip keys we can't access
                Log.Debug("Startup items: {Source} {Path} not readable: {Error}", source, path, ex.Message);
            }
        }

        // WMI Startup items
        try
        {
            using var searcher = Wmi.Searcher("SELECT * FROM Win32_StartupCommand");
            foreach (ManagementObject obj in searcher.Get())
            {
                items.Add(new StartupItem
                {
                    Name = obj["Name"]?.ToString(),
                    Command = obj["Command"]?.ToString(),
                    Source = obj["Location"]?.ToString(),
                    User = obj["User"]?.ToString(),
                    Type = "StartupCommand"
                });
            }
        }
        catch (Exception ex)
        {
            Log.Debug("Startup commands (Win32_StartupCommand) not readable: {Error}", ex.Message);
        }

        return items;
    }

    private static object GetScheduledTasks()
    {
        // For full task scheduler info, we'd need to use Task Scheduler COM
        // For now, just get basic info via WMI
        try
        {
            using var searcher = Wmi.Searcher(
                "root\\Microsoft\\Windows\\TaskScheduler",
                "SELECT * FROM MSFT_ScheduledTask WHERE State = 3"); // 3 = Ready
            
            var tasks = new List<object>();

            foreach (ManagementObject obj in searcher.Get())
            {
                tasks.Add(new
                {
                    name = obj["TaskName"]?.ToString(),
                    path = obj["TaskPath"]?.ToString(),
                    state = obj["State"]?.ToString()
                });
            }

            return tasks;
        }
        catch (Exception ex)
        {
            Log.Debug("Scheduled tasks not readable: {Error}", ex.Message);
            return new { note = "Detailed task info requires elevated permissions" };
        }
    }

    private static List<ShareInfo> GetShares()
    {
        var shares = new List<ShareInfo>();

        try
        {
            using var searcher = Wmi.Searcher("SELECT * FROM Win32_Share");

            foreach (ManagementObject obj in searcher.Get())
            {
                shares.Add(new ShareInfo
                {
                    Name = obj["Name"]?.ToString(),
                    Path = obj["Path"]?.ToString(),
                    Description = obj["Description"]?.ToString(),
                    Type = GetShareType(obj["Type"])
                });
            }

            return shares;
        }
        catch (Exception ex)
        {
            Log.Warning("Shares query (Win32_Share) failed: {Error}", ex.Message);
            return shares;
        }
    }

    private static string GetShareType(object? type)
    {
        if (type == null) return "Unknown";
        return Convert.ToUInt32(type) switch
        {
            0 => "Disk Drive",
            1 => "Print Queue",
            2 => "Device",
            3 => "IPC",
            2147483648 => "Admin Disk Drive",
            2147483649 => "Admin Print Queue",
            2147483650 => "Admin Device",
            2147483651 => "Admin IPC",
            _ => "Unknown"
        };
    }

    private static List<PrinterInfo> GetPrinters()
    {
        var printers = new List<PrinterInfo>();

        try
        {
            using var searcher = Wmi.Searcher("SELECT * FROM Win32_Printer");

            foreach (ManagementObject obj in searcher.Get())
            {
                printers.Add(new PrinterInfo
                {
                    Name = obj["Name"]?.ToString(),
                    DriverName = obj["DriverName"]?.ToString(),
                    PortName = obj["PortName"]?.ToString(),
                    IsDefault = Convert.ToBoolean(obj["Default"]),
                    IsNetwork = Convert.ToBoolean(obj["Network"]),
                    Status = obj["Status"]?.ToString()
                });
            }

            return printers;
        }
        catch (Exception ex)
        {
            Log.Warning("Printers query failed: {Error}", ex.Message);
            return printers;
        }
    }

    private static EnvironmentVars GetEnvironmentVariables()
    {
        var result = new EnvironmentVars();

        try
        {
            // System environment variables
            using (var key = Registry.LocalMachine.OpenSubKey(
                @"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"))
            {
                if (key != null)
                {
                    foreach (var name in key.GetValueNames())
                    {
                        var value = key.GetValue(name)?.ToString();
                        if (value != null)
                        {
                            result.System[name] = value;
                        }
                    }
                }
            }

            // User environment variables (current user context)
            using (var key = Registry.CurrentUser.OpenSubKey(@"Environment"))
            {
                if (key != null)
                {
                    foreach (var name in key.GetValueNames())
                    {
                        var value = key.GetValue(name)?.ToString();
                        if (value != null)
                        {
                            result.User[name] = value;
                        }
                    }
                }
            }

            return result;
        }
        catch (Exception ex)
        {
            Log.Warning("Environment variables not readable: {Error}", ex.Message);
            return result;
        }
    }

    private static string? ParseWmiDate(string? wmiDate)
    {
        if (string.IsNullOrEmpty(wmiDate) || wmiDate.Length < 14) return null;
        try
        {
            // Format: 20240115123456.000000+060
            var year = wmiDate.Substring(0, 4);
            var month = wmiDate.Substring(4, 2);
            var day = wmiDate.Substring(6, 2);
            var hour = wmiDate.Substring(8, 2);
            var min = wmiDate.Substring(10, 2);
            var sec = wmiDate.Substring(12, 2);
            return $"{year}-{month}-{day}T{hour}:{min}:{sec}";
        }
        catch
        {
            return wmiDate;
        }
    }
}
