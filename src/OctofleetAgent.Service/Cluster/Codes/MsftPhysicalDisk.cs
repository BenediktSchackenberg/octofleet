namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// MSFT_PhysicalDisk (root/Microsoft/Windows/Storage) - the codes the cluster inventory and the run decide by.
/// Doc: https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-physicaldisk (HealthStatus, Usage,
/// MediaType, BusType, CannotPoolReason). That page has no OperationalStatus value map: the values below are Windows' own
/// ValueMap/Values qualifiers of MSFT_PhysicalDisk.OperationalStatus, read on a Windows Server lab node (a lab node,
/// 2026-12-20, [wmiclass] with amended qualifiers) and matched by a real read (a drained node's disks: 53270 = 0xD016
/// In Maintenance Mode). Never from memory: the test (OctofleetAgent.Cluster.Tests, CodeTableChecks) pins every value
/// to these tables as text. Decide by the codes, never by the names - a German Windows names them in German.
/// </summary>
public static class MsftPhysicalDisk
{
    public static class HealthStatus
    {
        public const int Healthy = 0, Warning = 1, Unhealthy = 2, Unknown = 5;
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        { [0] = "Healthy", [1] = "Warning", [2] = "Unhealthy", [5] = "Unknown" };
    }

    public static class OperationalStatus
    {
        public const int Ok = 2, LostCommunication = 13,
            StartingMaintenance = 0xD01C, InMaintenance = 0xD016, StoppingMaintenance = 0xD01D;

        /// <summary>The codes of a disk on its way into, in, or on its way out of storage maintenance</summary>
        public static readonly int[] Maintenance = { StartingMaintenance, InMaintenance, StoppingMaintenance };

        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        {
            [0] = "Unknown", [1] = "Other", [2] = "OK", [3] = "Degraded", [4] = "Stressed", [5] = "Predictive Failure", [6] = "Error",
            [7] = "Non-Recoverable Error", [8] = "Starting", [9] = "Stopping", [10] = "Stopped", [11] = "In Service",
            [12] = "No Contact", [13] = "Lost Communication", [14] = "Aborted", [15] = "Dormant", [16] = "Supporting Entity in Error",
            [17] = "Completed", [18] = "Power Mode", [19] = "Relocating",
            [0xD004] = "Failed Media", [0xD005] = "Split", [0xD006] = "Stale Metadata", [0xD007] = "IO Error",
            [0xD008] = "Unrecognized Metadata", [0xD015] = "Removing From Pool", [0xD016] = "In Maintenance Mode",
            [0xD017] = "Updating Firmware", [0xD018] = "Device Hardware Error", [0xD019] = "Not Usable", [0xD01A] = "Transient Error",
            [0xD01C] = "Starting Maintenance Mode", [0xD01D] = "Stopping Maintenance Mode", [0xD025] = "Threshold Exceeded",
            [0xD026] = "Abnormal Latency",
        };
    }

    public static class Usage
    {
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        { [0] = "Unknown", [1] = "Auto-Select", [2] = "Manual-Select", [3] = "Hot Spare", [4] = "Retired", [5] = "Journal" };
    }

    public static class MediaType
    {
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        { [0] = "Unspecified", [3] = "HDD", [4] = "SSD", [5] = "SCM" };
    }

    public static class BusType
    {
        /// <summary>14 MAX is "reserved for system use" (not a bus): left out, shown as "Unknown (14)"</summary>
        public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
        {
            [0] = "Unknown", [1] = "SCSI", [2] = "ATAPI", [3] = "ATA", [4] = "1394", [5] = "SSA", [6] = "Fibre Channel", [7] = "USB",
            [8] = "RAID", [9] = "iSCSI", [10] = "SAS", [11] = "SATA", [12] = "SD", [13] = "MMC", [15] = "File Backed Virtual",
            [16] = "Storage Spaces", [17] = "NVMe",
        };
    }

    public static class CannotPoolReason
    {
        /// <summary>"In a Pool": the pool's disks (the boot disk and spare drives are not)</summary>
        public const int InAPool = 2;
    }
}
