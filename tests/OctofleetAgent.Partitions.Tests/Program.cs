using OctofleetAgent.Service.Inventory;

// The partitions Windows needs without a drive letter (EFI, System Reserved, recovery) and where the
// Windows Recovery Environment is, from the facts the agent reads (MSFT_Partition, MSFT_Volume, MSFT_Disk)
// and ReAgent.xml.

const ulong MB = 1024 * 1024;
const string DiskGuid = "{4A2B1C3D-0000-4000-8000-123456789ABC}";

PartitionFacts Gpt(int number, string? type, ulong offset, ulong sizeMb, ulong? freeMb, char letter = '\0', string? fs = null, bool system = false) =>
    new(0, number, type, 0, system, letter, offset, sizeMb * MB, fs, freeMb * MB, DiskGuid, null);

// a UEFI installation: EFI 100 MB, MSR, C:, Recovery 750 MB at the end
var uefi = new List<PartitionFacts>
{
    Gpt(1, "{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}", 1 * MB, 100, 68, fs: "FAT32", system: true),
    Gpt(2, "{e3c9e316-0b5c-4db8-817d-f92df00215ae}", 101 * MB, 16, null),
    Gpt(3, "{ebd0a0a2-b9e5-4433-87c0-68b6b72699c7}", 117 * MB, 128_000, 60_000, 'C', "NTFS"),
    Gpt(4, "{DE94BBA4-06D1-4D40-A16A-BFD50179D6AC}", 128_117 * MB, 750, 120, fs: "NTFS"),
};
var reAgentEnabled = $$"""
    <?xml version='1.0' encoding='utf-8' standalone='yes'?>
    <WindowsRE version="2.0">
      <WinreBCD id="{f6c6c4f7-1234-11ee-8000-000000000000}"/>
      <WinreLocation path="\Recovery\WindowsRE" id="0" offset="{{128_117 * MB}}" guid="{{DiskGuid}}"/>
      <ImageLocation path="" id="0" offset="0" guid="{00000000-0000-0000-0000-000000000000}"/>
      <InstallState state="1"/>
    </WindowsRE>
    """;
var (parts, winre) = SystemPartitions.Build(uefi, reAgentEnabled, 'C');
Assert(parts.Select(p => p.Role).SequenceEqual(new[] { "efi", "msr", "recovery" }), $"UEFI: EFI, MSR and recovery, not C: (got {string.Join(",", parts.Select(p => p.Role))})");
Assert(parts[0].SizeMB == 100 && parts[0].FreeMB == 68 && parts[0].UsedPercent == 32 && parts[0].FileSystem == "FAT32", "EFI: size, free, used % and file system in MB");
Assert(parts[1].SizeMB == 16 && parts[1].FreeMB == null && parts[1].FileSystem == null, "MSR: 16 MB, no file system, no free space");
Assert(parts[2].FreeMB == 120 && parts[2].HoldsWinre && !parts[0].HoldsWinre, "the recovery partition holds WinRE (offset from ReAgent.xml), the GPT type in any case");
Assert(winre.Enabled == true && winre.Location == "recovery" && winre.PartitionNumber == 4 && winre.Error == null, "WinRE enabled, on the recovery partition 4");

// A layout like one test server's: MSR before the ESP and a second MSR after it - both are listed
var twoMsr = new List<PartitionFacts>
{
    Gpt(1, SystemPartitions.MsrGptType.ToUpperInvariant(), 1 * MB, 16, null),
    Gpt(2, SystemPartitions.EfiGptType, 17 * MB, 100, 60, fs: "FAT32", system: true),
    Gpt(3, SystemPartitions.MsrGptType, 117 * MB, 16, null),
    Gpt(4, "{ebd0a0a2-b9e5-4433-87c0-68b6b72699c7}", 133 * MB, 128_000, 60_000, 'C', "NTFS"),
};
(parts, _) = SystemPartitions.Build(twoMsr, null, 'C');
Assert(parts.Select(p => p.Role).SequenceEqual(new[] { "msr", "efi", "msr" }), $"two MSRs and the ESP in disk order (got {string.Join(",", parts.Select(p => p.Role))})");
Assert(SystemPartitions.ListVersion == 2, "the list version says MSRs are reported");

// WinRE disabled: no location, nothing holds it
var reAgentDisabled = reAgentEnabled.Replace("state=\"1\"", "state=\"0\"");
(parts, winre) = SystemPartitions.Build(uefi, reAgentDisabled, 'C');
Assert(winre.Enabled == false && winre.Location == null && !parts.Any(p => p.HoldsWinre), "WinRE disabled: no location, no partition holds it");

// WinRE in C:\Recovery (offset of the Windows partition)
var onWindows = reAgentEnabled.Replace($"offset=\"{128_117 * MB}\"", $"offset=\"{117 * MB}\"");
(parts, winre) = SystemPartitions.Build(uefi, onWindows, 'C');
Assert(winre.Location == "windows" && winre.PartitionNumber == 3 && !parts.Any(p => p.HoldsWinre), "WinRE on the Windows partition: location windows");

// no ReAgent.xml: unknown, said so
(_, winre) = SystemPartitions.Build(uefi, null, 'C');
Assert(winre.Enabled == null && winre.Error == "ReAgent.xml not found", "no ReAgent.xml: WinRE unknown, with the reason");

// a broken file does not lose the partitions
(parts, winre) = SystemPartitions.Build(uefi, "<WindowsRE", 'C');
Assert(parts.Count == 3 && winre.Error?.StartsWith("ReAgent.xml unreadable") == true, "an unreadable ReAgent.xml keeps the partitions");

// BIOS/MBR: System Reserved (active, no letter) and an MBR recovery partition (0x27); same offset on a second disk
var mbr = new List<PartitionFacts>
{
    new(0, 1, null, 7, true, '\0', 1 * MB, 500 * MB, "NTFS", 470 * MB, null, 0x1234ABCD),
    new(0, 2, null, 7, false, 'C', 501 * MB, 60_000 * MB, "NTFS", 20_000 * MB, null, 0x1234ABCD),
    new(0, 3, null, 0x27, false, '\0', 60_501 * MB, 600 * MB, "NTFS", 90 * MB, null, 0x1234ABCD),
    new(1, 3, null, 7, false, 'D', 60_501 * MB, 900 * MB, "NTFS", 800 * MB, null, 0x0BADF00D),
};
var reAgentMbr = $$"""
    <WindowsRE version="2.0">
      <WinreLocation path="\Recovery\WindowsRE" id="{{0x1234ABCD}}" offset="{{60_501 * MB}}" guid="{00000000-0000-0000-0000-000000000000}"/>
      <InstallState state="1"/>
    </WindowsRE>
    """;
(parts, winre) = SystemPartitions.Build(mbr, reAgentMbr, 'C');
Assert(parts.Select(p => p.Role).SequenceEqual(new[] { "systemReserved", "recovery" }), "BIOS/MBR: System Reserved and the 0x27 recovery partition, not C: or D:");
Assert(winre.Location == "recovery" && winre.DiskNumber == 0 && parts[1].HoldsWinre, "same offset on two disks: the MBR disk signature picks the right one");

// Windows boots from C: (no separate system partition), no recovery partition
var single = new List<PartitionFacts> { new(0, 1, null, 7, true, 'C', 1 * MB, 60_000 * MB, "NTFS", 1_000 * MB, null, 0x1) };
(parts, _) = SystemPartitions.Build(single, null, 'C');
Assert(parts.Count == 0, "C: as the system partition is not a System Reserved partition");

// a partition without a readable volume: size, no free space
(parts, _) = SystemPartitions.Build(new List<PartitionFacts> { Gpt(4, SystemPartitions.RecoveryGptType, 1 * MB, 500, null) }, null, 'C');
Assert(parts[0].FreeMB == null && parts[0].UsedPercent == null && parts[0].SizeMB == 500, "no volume: the size, but no free space or use");

Console.WriteLine(failures == 0 ? "All system partition tests passed" : $"{failures} system partition test(s) failed");
return failures == 0 ? 0 : 1;

void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

partial class Program { static int failures; }
