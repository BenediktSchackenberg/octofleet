using System.Xml.Linq;

namespace OctofleetAgent.Service.Inventory;

/// <summary>A partition Windows needs that has no drive letter: the EFI system partition (UEFI), the
/// Microsoft Reserved Partition (MSR, GPT), the System Reserved partition (BIOS/MBR) or a recovery partition. Sizes in MB: they are a few hundred MB,
/// GB would round them away.</summary>
public class SystemPartitionInfo
{
    /// <summary>efi | msr | systemReserved | recovery</summary>
    public string Role { get; set; } = "";
    public int DiskNumber { get; set; }
    public int PartitionNumber { get; set; }
    public string? FileSystem { get; set; }
    public double SizeMB { get; set; }
    /// <summary>null when the partition has no volume Windows can read (no file system, not mounted)</summary>
    public double? FreeMB { get; set; }
    public double? UsedPercent { get; set; }
    /// <summary>The Windows Recovery Environment (winre.wim) is on this partition</summary>
    public bool HoldsWinre { get; set; }
}

/// <summary>The Windows Recovery Environment as ReAgent.xml describes it.</summary>
public class WinreInfo
{
    /// <summary>true enabled, false disabled, null unknown (no ReAgent.xml)</summary>
    public bool? Enabled { get; set; }
    /// <summary>recovery | efi | systemReserved | windows | other | null (not found or disabled)</summary>
    public string? Location { get; set; }
    public int? DiskNumber { get; set; }
    public int? PartitionNumber { get; set; }
    public string? Error { get; set; }
}

/// <summary>What the agent reads of one partition (MSFT_Partition, its MSFT_Volume and MSFT_Disk).</summary>
public record PartitionFacts(
    int DiskNumber, int PartitionNumber, string? GptType, int MbrType, bool IsSystem, char DriveLetter,
    ulong Offset, ulong Size, string? FileSystem, ulong? FreeBytes, string? DiskGuid, uint? DiskSignature);

/// <summary>Picks the system partitions and the WinRE location from the partition facts - no WMI here, so
/// the rules can be tested anywhere.</summary>
public static class SystemPartitions
{
    public const string EfiGptType = "{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}";
    public const string RecoveryGptType = "{de94bba4-06d1-4d40-a16a-bfd50179d6ac}";
    /// <summary>Microsoft Reserved Partition: no file system, 16 MB (128 MB on older Windows), after the ESP</summary>
    public const string MsrGptType = "{e3c9e316-0b5c-4db8-817d-f92df00215ae}";
    /// <summary>Version of the partition list: 2 lists MSR partitions too, so the server can tell a missing MSR
    /// from an agent that does not report it</summary>
    public const int ListVersion = 2;
    /// <summary>MBR partition type of a hidden recovery partition (0x27)</summary>
    public const int MbrRecoveryType = 0x27;

    public static string? Role(PartitionFacts p)
    {
        var gpt = p.GptType?.Trim().ToLowerInvariant();
        if (gpt == EfiGptType) return "efi";
        if (gpt == RecoveryGptType) return "recovery";
        if (gpt == MsrGptType) return "msr";
        if (string.IsNullOrEmpty(gpt) || gpt == "{00000000-0000-0000-0000-000000000000}")
        {
            if (p.MbrType == MbrRecoveryType) return "recovery";
            // BIOS/MBR: the active system partition without a drive letter ("System Reserved");
            // when Windows boots from C: itself there is none
            if (p.IsSystem && p.DriveLetter == '\0') return "systemReserved";
        }
        return null;
    }

    /// <summary>(enabled, offset of the WinRE partition, disk GUID, MBR disk signature) from ReAgent.xml.
    /// The file is the same in every language (reagentc's output is translated).</summary>
    public static (bool? Enabled, ulong? Offset, string? DiskGuid, uint? DiskSignature) ParseReAgent(string? xml)
    {
        if (string.IsNullOrWhiteSpace(xml)) return (null, null, null, null);
        var root = XDocument.Parse(xml).Root;
        var state = root?.Element("InstallState")?.Attribute("state")?.Value;
        bool? enabled = state == "1" ? true : state == "0" ? false : null;
        var location = root?.Element("WinreLocation");
        ulong? offset = ulong.TryParse(location?.Attribute("offset")?.Value, out var o) && o > 0 ? o : null;
        var guid = location?.Attribute("guid")?.Value;
        if (guid != null && guid.Trim('{', '}').All(c => c == '0' || c == '-')) guid = null;
        uint? signature = uint.TryParse(location?.Attribute("id")?.Value, out var id) && id > 0 ? id : null;
        return (enabled, offset, guid, signature);
    }

    /// <summary>The system partitions with their free space, and where WinRE is.</summary>
    public static (List<SystemPartitionInfo> Partitions, WinreInfo Winre) Build(
        IReadOnlyList<PartitionFacts> partitions, string? reAgentXml, char systemDrive)
    {
        var winre = new WinreInfo();
        PartitionFacts? winrePartition = null;
        try
        {
            var (enabled, offset, diskGuid, signature) = ParseReAgent(reAgentXml);
            winre.Enabled = enabled;
            if (reAgentXml == null) winre.Error = "ReAgent.xml not found";
            if (enabled == true && offset != null)
            {
                var candidates = partitions.Where(p => p.Offset == offset).ToList();
                winrePartition = candidates.Count == 1 ? candidates[0] : candidates.FirstOrDefault(p =>
                    (diskGuid != null && string.Equals(p.DiskGuid?.Trim('{', '}'), diskGuid.Trim('{', '}'), StringComparison.OrdinalIgnoreCase))
                    || (signature != null && p.DiskSignature == signature));
            }
        }
        catch (Exception ex)
        {
            winre.Error = $"ReAgent.xml unreadable: {ex.Message}";
        }

        if (winrePartition != null)
        {
            winre.DiskNumber = winrePartition.DiskNumber;
            winre.PartitionNumber = winrePartition.PartitionNumber;
            winre.Location = Role(winrePartition)
                ?? (char.ToUpperInvariant(winrePartition.DriveLetter) == char.ToUpperInvariant(systemDrive) ? "windows" : "other");
        }

        var result = new List<SystemPartitionInfo>();
        foreach (var p in partitions.OrderBy(p => p.DiskNumber).ThenBy(p => p.PartitionNumber))
        {
            var role = Role(p);
            if (role == null) continue;
            double sizeMb = Math.Round(p.Size / 1024.0 / 1024.0, 1);
            double? freeMb = p.FreeBytes is { } free ? Math.Round(free / 1024.0 / 1024.0, 1) : null;
            result.Add(new SystemPartitionInfo
            {
                Role = role,
                DiskNumber = p.DiskNumber,
                PartitionNumber = p.PartitionNumber,
                FileSystem = string.IsNullOrWhiteSpace(p.FileSystem) ? null : p.FileSystem,
                SizeMB = sizeMb,
                FreeMB = freeMb,
                UsedPercent = freeMb is { } f && sizeMb > 0 ? Math.Round((1 - f / sizeMb) * 100, 1) : null,
                HoldsWinre = winrePartition != null && p.DiskNumber == winrePartition.DiskNumber
                    && p.PartitionNumber == winrePartition.PartitionNumber,
            });
        }
        return (result, winre);
    }
}
