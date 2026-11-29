using System.Diagnostics;
using System.Management;
using System.Text.Json;
using Microsoft.Win32;

namespace OctofleetAgent.Service.Inventory;

// DTOs for type-safe returns
public class CpuInfo
{
    public string? Name { get; set; }
    public string? Manufacturer { get; set; }
    public int Cores { get; set; }
    public int LogicalProcessors { get; set; }
    public int MaxClockSpeedMHz { get; set; }
    public string? Architecture { get; set; }
    public string? SocketDesignation { get; set; }
    public int L2CacheKB { get; set; }
    public int L3CacheKB { get; set; }
    public string? ProcessorId { get; set; }
}

public class RamModule
{
    public string? Manufacturer { get; set; }
    public string? PartNumber { get; set; }
    public string? SerialNumber { get; set; }
    public double CapacityGB { get; set; }
    public int SpeedMHz { get; set; }
    public string? FormFactor { get; set; }
    public string? MemoryType { get; set; }
    public string? BankLabel { get; set; }
    public string? DeviceLocator { get; set; }
}

public class RamInfo
{
    public double TotalGB { get; set; }
    public int ModuleCount { get; set; }
    public List<RamModule> Modules { get; set; } = new();
}

public class DiskInfo
{
    public string? Model { get; set; }
    public string? Manufacturer { get; set; }
    public string? SerialNumber { get; set; }
    public double SizeGB { get; set; }
    public string? InterfaceType { get; set; }
    public string? MediaType { get; set; }
    public int Partitions { get; set; }
    public string? DeviceId { get; set; }
    // SMART / Health data
    public string? HealthStatus { get; set; }  // Healthy, Warning, Unhealthy, Unknown
    public string? BusType { get; set; }       // NVMe, SATA, SAS, USB
    public bool? IsSsd { get; set; }
    public int? Temperature { get; set; }      // Celsius (if available)
    public int? PowerOnHours { get; set; }     // Total hours powered on
    public int? WearLevel { get; set; }        // SSD wear percentage (0-100)
}

public class VolumeInfo
{
    public string? DriveLetter { get; set; }
    public string? VolumeName { get; set; }
    public string? FileSystem { get; set; }
    public double SizeGB { get; set; }
    public double FreeGB { get; set; }
    public double UsedPercent { get; set; }
}

public class DiskResult
{
    public List<DiskInfo> Physical { get; set; } = new();
    public List<VolumeInfo> Volumes { get; set; } = new();
    /// <summary>EFI, System Reserved and recovery partitions (no drive letter, so not in Volumes)</summary>
    public List<SystemPartitionInfo> SystemPartitions { get; set; } = new();
    /// <summary>2: the list includes MSR partitions (SystemPartitions.ListVersion)</summary>
    public int SystemPartitionsVersion { get; set; } = OctofleetAgent.Service.Inventory.SystemPartitions.ListVersion;
    public WinreInfo? Winre { get; set; }
}

public class MainboardInfo
{
    public string? Manufacturer { get; set; }
    public string? Product { get; set; }
    public string? Version { get; set; }
    public string? SerialNumber { get; set; }
    public string? Error { get; set; }
}

public class BiosInfo
{
    public string? Manufacturer { get; set; }
    public string? Name { get; set; }
    public string? Version { get; set; }
    public string? SmbiosVersion { get; set; }
    public string? ReleaseDate { get; set; }
    public string? SerialNumber { get; set; }
    public string? Uuid { get; set; }
    public bool? IsUefi { get; set; }
    public string? SecureBootState { get; set; }
    public string? Error { get; set; }
}

public class VirtualizationInfo
{
    public bool IsVirtual { get; set; }
    public string? Hypervisor { get; set; }
    public string? Model { get; set; }
    public string? Manufacturer { get; set; }
    public string? Error { get; set; }
}

public class GpuInfo
{
    public string? Name { get; set; }
    public string? Manufacturer { get; set; }
    public string? DriverVersion { get; set; }
    public string? DriverDate { get; set; }
    public double? VideoMemoryGB { get; set; }
    public string? CurrentResolution { get; set; }
    public string? RefreshRate { get; set; }
}

public class NicInfo
{
    public string? Name { get; set; }
    public string? Manufacturer { get; set; }
    public string? MacAddress { get; set; }
    public long? SpeedMbps { get; set; }
    public string? ConnectionStatus { get; set; }
    public string? AdapterType { get; set; }
    public string? DeviceId { get; set; }
}

public class NicConfig
{
    public string[]? IpAddresses { get; set; }
    public string[]? Gateways { get; set; }
    public string[]? DnsServers { get; set; }
    public bool DhcpEnabled { get; set; }
}

public class NicResult
{
    public List<NicInfo> Adapters { get; set; } = new();
    public Dictionary<string, NicConfig> Configurations { get; set; } = new();
}

public class HardwareResult
{
    public object? Cpu { get; set; }
    public RamInfo? Ram { get; set; }
    public DiskResult? Disks { get; set; }
    public MainboardInfo? Mainboard { get; set; }
    public BiosInfo? Bios { get; set; }
    public VirtualizationInfo? Virtualization { get; set; }
    public List<GpuInfo>? Gpu { get; set; }
    public NicResult? Nics { get; set; }
}

/// <summary>
/// Collects hardware information via WMI
/// </summary>
public static class HardwareCollector
{
    private static readonly Serilog.ILogger Log = Serilog.Log.ForContext(typeof(HardwareCollector));

    public static async Task<HardwareResult> CollectAsync()
    {
        return await Task.Run(() =>
        {
            return new HardwareResult
            {
                Cpu = GetCpuInfo(),
                Ram = GetRamInfo(),
                Disks = GetDiskInfo(),
                Mainboard = GetMainboardInfo(),
                Bios = GetBiosInfo(),
                Virtualization = GetVirtualizationInfo(),
                Gpu = GetGpuInfo(),
                Nics = GetNicInfo()
            };
        });
    }

    private static object GetCpuInfo()
    {
        try
        {
            using var searcher = Wmi.Searcher("SELECT * FROM Win32_Processor");
            var cpus = new List<CpuInfo>();
            
            foreach (ManagementObject obj in searcher.Get())
            {
                cpus.Add(new CpuInfo
                {
                    Name = obj["Name"]?.ToString()?.Trim(),
                    Manufacturer = obj["Manufacturer"]?.ToString(),
                    Cores = Convert.ToInt32(obj["NumberOfCores"] ?? 0),
                    LogicalProcessors = Convert.ToInt32(obj["NumberOfLogicalProcessors"] ?? 0),
                    MaxClockSpeedMHz = Convert.ToInt32(obj["MaxClockSpeed"] ?? 0),
                    Architecture = GetArchitecture(obj["Architecture"]),
                    SocketDesignation = obj["SocketDesignation"]?.ToString(),
                    L2CacheKB = Convert.ToInt32(obj["L2CacheSize"] ?? 0),
                    L3CacheKB = Convert.ToInt32(obj["L3CacheSize"] ?? 0),
                    ProcessorId = obj["ProcessorId"]?.ToString()
                });
            }
            
            return cpus.Count == 1 ? cpus[0] : cpus;
        }
        catch (Exception ex)
        {
            Log.Warning("CPU query (Win32_Processor) failed: {Error}", ex.Message);
            return new { error = ex.Message };
        }
    }

    private static string GetArchitecture(object? arch)
    {
        if (arch == null) return "Unknown";
        return Convert.ToInt32(arch) switch
        {
            0 => "x86",
            5 => "ARM",
            9 => "x64",
            12 => "ARM64",
            _ => "Unknown"
        };
    }

    private static RamInfo GetRamInfo()
    {
        try
        {
            using var searcher = Wmi.Searcher("SELECT * FROM Win32_PhysicalMemory");
            var modules = new List<RamModule>();
            long totalBytes = 0;

            foreach (ManagementObject obj in searcher.Get())
            {
                var capacity = Convert.ToInt64(obj["Capacity"] ?? 0);
                totalBytes += capacity;
                
                modules.Add(new RamModule
                {
                    Manufacturer = obj["Manufacturer"]?.ToString()?.Trim(),
                    PartNumber = obj["PartNumber"]?.ToString()?.Trim(),
                    SerialNumber = obj["SerialNumber"]?.ToString()?.Trim(),
                    CapacityGB = Math.Round(capacity / 1024.0 / 1024.0 / 1024.0, 2),
                    SpeedMHz = Convert.ToInt32(obj["Speed"] ?? 0),
                    FormFactor = GetFormFactor(obj["FormFactor"]),
                    MemoryType = GetMemoryType(obj["SMBIOSMemoryType"]),
                    BankLabel = obj["BankLabel"]?.ToString(),
                    DeviceLocator = obj["DeviceLocator"]?.ToString()
                });
            }

            return new RamInfo
            {
                TotalGB = Math.Round(totalBytes / 1024.0 / 1024.0 / 1024.0, 2),
                ModuleCount = modules.Count,
                Modules = modules
            };
        }
        catch (Exception ex)
        {
            Log.Warning("RAM query (Win32_PhysicalMemory) failed: {Error}", ex.Message);
            return new RamInfo();
        }
    }

    private static string GetFormFactor(object? ff)
    {
        if (ff == null) return "Unknown";
        return Convert.ToInt32(ff) switch
        {
            8 => "DIMM",
            12 => "SODIMM",
            _ => "Unknown"
        };
    }

    private static string GetMemoryType(object? mt)
    {
        if (mt == null) return "Unknown";
        return Convert.ToInt32(mt) switch
        {
            20 => "DDR",
            21 => "DDR2",
            24 => "DDR3",
            26 => "DDR4",
            34 => "DDR5",
            _ => "Unknown"
        };
    }

    private static DiskResult GetDiskInfo()
    {
        var result = new DiskResult();

        try
        {
            // Get SMART/Health data from Storage WMI provider (MSFT_PhysicalDisk)
            var healthData = GetDiskHealthData();
            
            // Physical disks from Win32_DiskDrive
            using (var searcher = Wmi.Searcher("SELECT * FROM Win32_DiskDrive"))
            {
                foreach (ManagementObject obj in searcher.Get())
                {
                    var sizeBytes = Convert.ToInt64(obj["Size"] ?? 0);
                    var model = obj["Model"]?.ToString()?.Trim() ?? "";
                    var serialNumber = obj["SerialNumber"]?.ToString()?.Trim();
                    var diskNumber = obj["Index"]?.ToString();
                    
                    var disk = new DiskInfo
                    {
                        Model = model,
                        Manufacturer = obj["Manufacturer"]?.ToString()?.Trim(),
                        SerialNumber = serialNumber,
                        SizeGB = Math.Round(sizeBytes / 1024.0 / 1024.0 / 1024.0, 2),
                        InterfaceType = obj["InterfaceType"]?.ToString(),
                        MediaType = obj["MediaType"]?.ToString(),
                        Partitions = Convert.ToInt32(obj["Partitions"] ?? 0),
                        DeviceId = obj["DeviceID"]?.ToString()
                    };
                    
                    // Match the Storage provider's data: by disk number (Win32_DiskDrive.Index =
                    // MSFT_PhysicalDisk.DeviceId), else serial number, else a model only one disk has.
                    // Serial and model often differ between the two classes or are empty (e.g. Hyper-V:
                    // "Microsoft Virtual Disk" vs "Virtual Disk", no serial), so the number comes first.
                    var health = FindDiskHealth(healthData, diskNumber, serialNumber, model);
                    if (health != null)
                    {
                        disk.HealthStatus = health.HealthStatus;
                        disk.BusType = health.BusType;
                        disk.IsSsd = health.IsSsd;
                        disk.Temperature = health.Temperature;
                        disk.PowerOnHours = health.PowerOnHours;
                        disk.WearLevel = health.WearLevel;
                    }
                    
                    result.Physical.Add(disk);
                }
            }

            // Add logical disk info (free space)
            using (var searcher = Wmi.Searcher("SELECT * FROM Win32_LogicalDisk WHERE DriveType=3"))
            {
                foreach (ManagementObject obj in searcher.Get())
                {
                    var sizeBytes = Convert.ToInt64(obj["Size"] ?? 0);
                    var freeBytes = Convert.ToInt64(obj["FreeSpace"] ?? 0);
                    
                    result.Volumes.Add(new VolumeInfo
                    {
                        DriveLetter = obj["DeviceID"]?.ToString(),
                        VolumeName = obj["VolumeName"]?.ToString(),
                        FileSystem = obj["FileSystem"]?.ToString(),
                        SizeGB = Math.Round(sizeBytes / 1024.0 / 1024.0 / 1024.0, 2),
                        FreeGB = Math.Round(freeBytes / 1024.0 / 1024.0 / 1024.0, 2),
                        UsedPercent = sizeBytes > 0 
                            ? Math.Round((1 - (freeBytes / (double)sizeBytes)) * 100, 1) 
                            : 0
                    });
                }
            }

            (result.SystemPartitions, result.Winre) = GetSystemPartitions();
            return result;
        }
        catch (Exception ex)
        {
            Log.Warning("Disk query failed after {Disks} disk(s) and {Volumes} volume(s): {Error}",
                result.Physical.Count, result.Volumes.Count, ex.Message);
            return result;
        }
    }

    /// <summary>The partitions without a drive letter that Windows needs (EFI, System Reserved, recovery)
    /// with their free space, and where WinRE is: three queries on the Storage provider and ReAgent.xml,
    /// once per inventory push. Never fails the disk inventory.</summary>
    private static (List<SystemPartitionInfo>, WinreInfo) GetSystemPartitions()
    {
        try
        {
            var scope = Wmi.Scope(@"\\.\root\Microsoft\Windows\Storage");
            scope.Connect();

            var disks = new Dictionary<int, (string? Guid, uint? Signature)>();
            using (var searcher = Wmi.Searcher(scope, new ObjectQuery("SELECT Number, Guid, Signature FROM MSFT_Disk")))
            {
                foreach (ManagementObject obj in searcher.Get())
                {
                    if (obj["Number"] == null) continue;
                    var signature = obj["Signature"] != null ? Convert.ToUInt32(obj["Signature"]) : (uint?)null;
                    disks[Convert.ToInt32(obj["Number"])] = (obj["Guid"]?.ToString(), signature);
                }
            }

            // free space by volume path (\\?\Volume{guid}\), the partitions list theirs in AccessPaths
            var volumes = new Dictionary<string, (string? FileSystem, ulong? Free)>(StringComparer.OrdinalIgnoreCase);
            using (var searcher = Wmi.Searcher(scope, new ObjectQuery("SELECT Path, FileSystem, SizeRemaining FROM MSFT_Volume")))
            {
                foreach (ManagementObject obj in searcher.Get())
                {
                    var path = obj["Path"]?.ToString();
                    if (string.IsNullOrEmpty(path)) continue;
                    volumes[path] = (obj["FileSystem"]?.ToString(),
                        obj["SizeRemaining"] != null ? Convert.ToUInt64(obj["SizeRemaining"]) : null);
                }
            }

            var facts = new List<PartitionFacts>();
            using (var searcher = Wmi.Searcher(scope, new ObjectQuery(
                "SELECT DiskNumber, PartitionNumber, GptType, MbrType, IsSystem, DriveLetter, Offset, Size, AccessPaths FROM MSFT_Partition")))
            {
                foreach (ManagementObject obj in searcher.Get())
                {
                    var diskNumber = Convert.ToInt32(obj["DiskNumber"] ?? 0);
                    var letter = obj["DriveLetter"] switch { char c => c, ushort u => (char)u, _ => '\0' };
                    (string? FileSystem, ulong? Free) volume = (null, null);
                    foreach (var path in obj["AccessPaths"] as string[] ?? Array.Empty<string>())
                    {
                        if (volumes.TryGetValue(path, out var found)) { volume = found; break; }
                    }
                    disks.TryGetValue(diskNumber, out var disk);
                    facts.Add(new PartitionFacts(
                        diskNumber, Convert.ToInt32(obj["PartitionNumber"] ?? 0), obj["GptType"]?.ToString(),
                        Convert.ToInt32(obj["MbrType"] ?? 0), obj["IsSystem"] is true, letter,
                        Convert.ToUInt64(obj["Offset"] ?? 0UL), Convert.ToUInt64(obj["Size"] ?? 0UL),
                        volume.FileSystem, volume.Free, disk.Guid, disk.Signature));
                }
            }

            string? reAgent = null;
            var reAgentPath = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "Recovery", "ReAgent.xml");
            try { if (File.Exists(reAgentPath)) reAgent = File.ReadAllText(reAgentPath); }
            catch (Exception ex) { Log.Debug("ReAgent.xml not readable: {Error}", ex.Message); }

            var systemDrive = (Environment.GetEnvironmentVariable("SystemDrive") ?? "C:")[0];
            return SystemPartitions.Build(facts, reAgent, systemDrive);
        }
        catch (Exception ex)
        {
            Log.Warning("System partition query failed: {Error}", ex.Message);
            return (new List<SystemPartitionInfo>(), new WinreInfo { Error = ex.Message });
        }
    }

    private static Dictionary<string, DiskHealthInfo> GetDiskHealthData()
    {
        var healthData = new Dictionary<string, DiskHealthInfo>(StringComparer.OrdinalIgnoreCase);
        
        try
        {
            // Use Storage WMI provider for SMART data
            var scope = Wmi.Scope(@"\\.\root\Microsoft\Windows\Storage");
            scope.Connect();
            
            using var searcher = Wmi.Searcher(scope,
                new ObjectQuery("SELECT * FROM MSFT_PhysicalDisk"));
            
            var modelCount = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
            foreach (ManagementObject obj in searcher.Get())
            {
                var serialNumber = obj["SerialNumber"]?.ToString()?.Trim();
                var model = obj["Model"]?.ToString()?.Trim();
                var diskNumber = obj["DeviceId"]?.ToString()?.Trim();
                
                var health = new DiskHealthInfo
                {
                    HealthStatus = GetHealthStatus(obj["HealthStatus"]),
                    BusType = GetBusType(obj["BusType"]),
                    IsSsd = IsSolidStateDrive(obj["MediaType"])
                };
                
                if (!string.IsNullOrEmpty(diskNumber)) healthData[NumberKey(diskNumber)] = health;
                if (!string.IsNullOrEmpty(serialNumber)) healthData[SerialKey(serialNumber)] = health;
                if (!string.IsNullOrEmpty(model))
                {
                    healthData[ModelKey(model)] = health;
                    modelCount[model] = modelCount.GetValueOrDefault(model) + 1;
                }
            }
            // A model several disks share identifies none of them
            foreach (var (model, count) in modelCount)
            {
                if (count > 1) healthData.Remove(ModelKey(model));
            }
        }
        catch (Exception ex)
        {
            // Storage WMI provider not available (older Windows, minimal installs)
            Log.Debug("Disk health (MSFT_PhysicalDisk) not available: {Error}", ex.Message);
        }
        
        // Try to get temperature from MSFT_StorageReliabilityCounter
        try
        {
            var scope = Wmi.Scope(@"\\.\root\Microsoft\Windows\Storage");
            scope.Connect();
            
            using var searcher = Wmi.Searcher(scope,
                new ObjectQuery("SELECT * FROM MSFT_StorageReliabilityCounter"));
            
            foreach (ManagementObject obj in searcher.Get())
            {
                // MSFT_StorageReliabilityCounter.DeviceId is the disk number, as MSFT_PhysicalDisk.DeviceId
                var diskNumber = obj["DeviceId"]?.ToString()?.Trim() ?? "";
                var temp = obj["Temperature"];
                var powerOn = obj["PowerOnHours"];
                var wear = obj["Wear"];
                
                if (healthData.TryGetValue(NumberKey(diskNumber), out var health))
                {
                    if (temp != null) health.Temperature = Convert.ToInt32(temp);
                    if (powerOn != null) health.PowerOnHours = Convert.ToInt32(powerOn);
                    if (wear != null) health.WearLevel = Convert.ToInt32(wear);
                }
            }
        }
        catch (Exception ex)
        {
            // Reliability counters not available
            Log.Debug("Disk reliability counters not available: {Error}", ex.Message);
        }
        
        return healthData;
    }

    private static string NumberKey(string diskNumber) => "disk:" + diskNumber;
    private static string SerialKey(string serialNumber) => "serial:" + serialNumber;
    private static string ModelKey(string model) => "model:" + model;

    private static DiskHealthInfo? FindDiskHealth(Dictionary<string, DiskHealthInfo> healthData,
        string? diskNumber, string? serialNumber, string? model)
    {
        if (!string.IsNullOrEmpty(diskNumber) && healthData.TryGetValue(NumberKey(diskNumber), out var health)) return health;
        if (!string.IsNullOrEmpty(serialNumber) && healthData.TryGetValue(SerialKey(serialNumber), out health)) return health;
        if (!string.IsNullOrEmpty(model) && healthData.TryGetValue(ModelKey(model), out health)) return health;
        return null;
    }

    private class DiskHealthInfo
    {
        public string? HealthStatus { get; set; }
        public string? BusType { get; set; }
        public bool? IsSsd { get; set; }
        public int? Temperature { get; set; }
        public int? PowerOnHours { get; set; }
        public int? WearLevel { get; set; }
    }

    private static string GetHealthStatus(object? status)
    {
        if (status == null) return "Unknown";
        return Convert.ToInt32(status) switch
        {
            0 => "Healthy",
            1 => "Warning",
            2 => "Unhealthy",
            5 => "Unknown",
            _ => "Unknown"
        };
    }

    private static string GetBusType(object? busType)
    {
        if (busType == null) return "Unknown";
        return Convert.ToInt32(busType) switch
        {
            1 => "SCSI",
            2 => "ATAPI",
            3 => "ATA",
            4 => "1394",
            5 => "SSA",
            6 => "Fibre Channel",
            7 => "USB",
            8 => "RAID",
            9 => "iSCSI",
            10 => "SAS",
            11 => "SATA",
            12 => "SD",
            13 => "MMC",
            14 => "MAX",
            15 => "File Backed Virtual",
            16 => "Storage Spaces",
            17 => "NVMe",
            18 => "Microsoft Reserved",
            _ => "Unknown"
        };
    }

    private static bool? IsSolidStateDrive(object? mediaType)
    {
        // MSFT_PhysicalDisk.MediaType: 4 = SSD, 3 = HDD, 5 = SCM, 0 = Unspecified (e.g. virtual disks)
        return mediaType == null ? null : Convert.ToInt32(mediaType) switch
        {
            4 => true,
            3 => false,
            _ => null,
        };
    }

    private static MainboardInfo GetMainboardInfo()
    {
        try
        {
            using var searcher = Wmi.Searcher("SELECT * FROM Win32_BaseBoard");
            foreach (ManagementObject obj in searcher.Get())
            {
                return new MainboardInfo
                {
                    Manufacturer = obj["Manufacturer"]?.ToString()?.Trim(),
                    Product = obj["Product"]?.ToString()?.Trim(),
                    Version = obj["Version"]?.ToString()?.Trim(),
                    SerialNumber = obj["SerialNumber"]?.ToString()?.Trim()
                };
            }
            return new MainboardInfo { Error = "No mainboard found" };
        }
        catch (Exception ex)
        {
            Log.Warning("Mainboard query (Win32_BaseBoard) failed: {Error}", ex.Message);
            return new MainboardInfo { Error = ex.Message };
        }
    }

    private static BiosInfo GetBiosInfo()
    {
        try
        {
            var result = new BiosInfo();
            
            // Basic BIOS info
            using (var searcher = Wmi.Searcher("SELECT * FROM Win32_BIOS"))
            {
                foreach (ManagementObject obj in searcher.Get())
                {
                    result.Manufacturer = obj["Manufacturer"]?.ToString()?.Trim();
                    result.Name = obj["Name"]?.ToString()?.Trim();
                    result.Version = obj["Version"]?.ToString()?.Trim();
                    result.SmbiosVersion = obj["SMBIOSBIOSVersion"]?.ToString()?.Trim();
                    result.ReleaseDate = ParseWmiDate(obj["ReleaseDate"]?.ToString());
                    result.SerialNumber = obj["SerialNumber"]?.ToString()?.Trim();
                    break;
                }
            }
            
            // UUID from Win32_ComputerSystemProduct
            using (var searcher = Wmi.Searcher("SELECT UUID FROM Win32_ComputerSystemProduct"))
            {
                foreach (ManagementObject obj in searcher.Get())
                {
                    result.Uuid = obj["UUID"]?.ToString()?.Trim();
                    break;
                }
            }
            
            // UEFI detection via registry
            try
            {
                using var key = Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Control\SecureBoot\State");
                if (key != null)
                {
                    result.IsUefi = true;
                    var secureBootEnabled = key.GetValue("UEFISecureBootEnabled");
                    result.SecureBootState = secureBootEnabled != null && Convert.ToInt32(secureBootEnabled) == 1 
                        ? "Enabled" 
                        : "Disabled";
                }
                else
                {
                    // Check for UEFI via firmware type
                    using var firmwareKey = Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Control\Session Manager\Environment");
                    if (firmwareKey != null)
                    {
                        var firmwareType = firmwareKey.GetValue("firmware_type")?.ToString();
                        result.IsUefi = firmwareType?.Equals("UEFI", StringComparison.OrdinalIgnoreCase) == true;
                    }
                }
            }
            catch (Exception ex)
            {
                // Can't determine UEFI status
                Log.Debug("UEFI status not readable: {Error}", ex.Message);
            }
            
            return result;
        }
        catch (Exception ex)
        {
            Log.Warning("BIOS query (Win32_BIOS) failed: {Error}", ex.Message);
            return new BiosInfo { Error = ex.Message };
        }
    }

    private static VirtualizationInfo GetVirtualizationInfo()
    {
        try
        {
            var result = new VirtualizationInfo();
            
            using var searcher = Wmi.Searcher("SELECT * FROM Win32_ComputerSystem");
            foreach (ManagementObject obj in searcher.Get())
            {
                result.Model = obj["Model"]?.ToString()?.Trim();
                result.Manufacturer = obj["Manufacturer"]?.ToString()?.Trim();
                
                // Detect hypervisor from model/manufacturer
                var model = result.Model?.ToLowerInvariant() ?? "";
                var manufacturer = result.Manufacturer?.ToLowerInvariant() ?? "";
                
                if (model.Contains("vmware") || manufacturer.Contains("vmware"))
                {
                    result.IsVirtual = true;
                    result.Hypervisor = "VMware";
                }
                else if (manufacturer.Contains("microsoft") && model.Contains("virtual"))
                {
                    result.IsVirtual = true;
                    result.Hypervisor = "Hyper-V";
                }
                else if (model.Contains("virtualbox") || manufacturer.Contains("innotek"))
                {
                    result.IsVirtual = true;
                    result.Hypervisor = "VirtualBox";
                }
                else if (model.Contains("kvm") || model.Contains("qemu"))
                {
                    result.IsVirtual = true;
                    result.Hypervisor = "KVM/QEMU";
                }
                else if (model.Contains("xen"))
                {
                    result.IsVirtual = true;
                    result.Hypervisor = "Xen";
                }
                else if (manufacturer.Contains("amazon") || model.Contains("hvm"))
                {
                    result.IsVirtual = true;
                    result.Hypervisor = "AWS";
                }
                else if (manufacturer.Contains("google"))
                {
                    result.IsVirtual = true;
                    result.Hypervisor = "GCP";
                }
                else if (model.Contains("azure") || manufacturer.Contains("microsoft") && !model.Contains("surface"))
                {
                    result.IsVirtual = true;
                    result.Hypervisor = "Azure";
                }
                else
                {
                    result.IsVirtual = false;
                    result.Hypervisor = "Physical";
                }
                
                break;
            }
            
            return result;
        }
        catch (Exception ex)
        {
            Log.Warning("Virtualization query failed: {Error}", ex.Message);
            return new VirtualizationInfo { Error = ex.Message };
        }
    }

    private static string? ParseWmiDate(string? wmiDate)
    {
        if (string.IsNullOrEmpty(wmiDate) || wmiDate.Length < 8) return null;
        try
        {
            var year = wmiDate.Substring(0, 4);
            var month = wmiDate.Substring(4, 2);
            var day = wmiDate.Substring(6, 2);
            return $"{year}-{month}-{day}";
        }
        catch
        {
            return wmiDate;
        }
    }

    private static List<GpuInfo> GetGpuInfo()
    {
        var gpus = new List<GpuInfo>();

        try
        {
            using var searcher = Wmi.Searcher("SELECT * FROM Win32_VideoController");

            foreach (ManagementObject obj in searcher.Get())
            {
                var ramBytes = Convert.ToInt64(obj["AdapterRAM"] ?? 0);
                
                gpus.Add(new GpuInfo
                {
                    Name = obj["Name"]?.ToString()?.Trim(),
                    Manufacturer = obj["AdapterCompatibility"]?.ToString()?.Trim(),
                    DriverVersion = obj["DriverVersion"]?.ToString(),
                    DriverDate = ParseWmiDate(obj["DriverDate"]?.ToString()),
                    VideoMemoryGB = ramBytes > 0 ? Math.Round(ramBytes / 1024.0 / 1024.0 / 1024.0, 2) : null,
                    CurrentResolution = $"{obj["CurrentHorizontalResolution"]}x{obj["CurrentVerticalResolution"]}",
                    RefreshRate = obj["CurrentRefreshRate"]?.ToString()
                });
            }

            return gpus;
        }
        catch (Exception ex)
        {
            Log.Warning("GPU query (Win32_VideoController) failed: {Error}", ex.Message);
            return gpus;
        }
    }

    private static NicResult GetNicInfo()
    {
        var result = new NicResult();

        try
        {
            using var searcher = Wmi.Searcher(
                "SELECT * FROM Win32_NetworkAdapter WHERE NetConnectionStatus IS NOT NULL");

            foreach (ManagementObject obj in searcher.Get())
            {
                var speedBps = Convert.ToInt64(obj["Speed"] ?? 0);
                
                result.Adapters.Add(new NicInfo
                {
                    Name = obj["Name"]?.ToString()?.Trim(),
                    Manufacturer = obj["Manufacturer"]?.ToString()?.Trim(),
                    MacAddress = obj["MACAddress"]?.ToString(),
                    SpeedMbps = speedBps > 0 ? speedBps / 1000000 : null,
                    ConnectionStatus = GetConnectionStatus(obj["NetConnectionStatus"]),
                    AdapterType = obj["AdapterType"]?.ToString(),
                    DeviceId = obj["DeviceID"]?.ToString()
                });
            }

            // Also get IP configuration
            using var configSearcher = Wmi.Searcher(
                "SELECT * FROM Win32_NetworkAdapterConfiguration WHERE IPEnabled=True");
            
            foreach (ManagementObject obj in configSearcher.Get())
            {
                var index = obj["Index"]?.ToString() ?? "";
                var ipAddresses = obj["IPAddress"] as string[];
                var gateways = obj["DefaultIPGateway"] as string[];
                var dnsServers = obj["DNSServerSearchOrder"] as string[];
                var dhcpEnabled = Convert.ToBoolean(obj["DHCPEnabled"]);
                
                result.Configurations[index] = new NicConfig
                {
                    IpAddresses = ipAddresses,
                    Gateways = gateways,
                    DnsServers = dnsServers,
                    DhcpEnabled = dhcpEnabled
                };
            }

            return result;
        }
        catch (Exception ex)
        {
            Log.Warning("Network adapter query (Win32_NetworkAdapter) failed: {Error}", ex.Message);
            return result;
        }
    }

    private static string GetConnectionStatus(object? status)
    {
        if (status == null) return "Unknown";
        return Convert.ToInt32(status) switch
        {
            0 => "Disconnected",
            1 => "Connecting",
            2 => "Connected",
            3 => "Disconnecting",
            4 => "Hardware not present",
            5 => "Hardware disabled",
            6 => "Hardware malfunction",
            7 => "Media disconnected",
            8 => "Authenticating",
            9 => "Authentication succeeded",
            10 => "Authentication failed",
            11 => "Invalid address",
            12 => "Credentials required",
            _ => "Unknown"
        };
    }
}
