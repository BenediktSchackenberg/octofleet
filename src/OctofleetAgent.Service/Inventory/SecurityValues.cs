using System.Globalization;

namespace OctofleetAgent.Service.Inventory;

/// <summary>How the in-process security inventory (<see cref="NativeSecurityProbes"/>) turns WMI and firmware
/// values into exactly what the PowerShell cmdlets gave before - no Windows API here, so it is tested anywhere.
/// The server and the node page read these values as they are (dates as "/Date(ms)/", enum names).</summary>
public static class SecurityValues
{
    /// <summary>Win32_Tpm.ManufacturerId: four ASCII bytes in network order, zero when unavailable.</summary>
    public static string TpmManufacturer(long? id)
    {
        if (id is null or <= 0 or > uint.MaxValue) return "";
        var value = (uint)id;
        return System.Text.Encoding.ASCII.GetString(new[] {
            (byte)(value >> 24), (byte)(value >> 16), (byte)(value >> 8), (byte)value
        }).TrimEnd('\0', ' ');
    }

    /// <summary>A DMTF/CIM datetime ("20261130133748.123456+060", minutes from UTC) as UTC; null when empty,
    /// a wildcard (*) or not valid</summary>
    public static DateTime? CimDate(string? dmtf)
    {
        if (string.IsNullOrEmpty(dmtf) || dmtf.Length < 25 || dmtf.Contains('*')) return null;
        if (!DateTime.TryParseExact(dmtf[..14], "yyyyMMddHHmmss", CultureInfo.InvariantCulture, DateTimeStyles.None, out var local))
            return null;
        if (!int.TryParse(dmtf.AsSpan(15, 6), NumberStyles.None, CultureInfo.InvariantCulture, out var micros)) return null;
        if (!int.TryParse(dmtf.AsSpan(22, 3), NumberStyles.None, CultureInfo.InvariantCulture, out var offset)) return null;
        var sign = dmtf[21] == '-' ? -1 : dmtf[21] == '+' ? 1 : 0;
        if (sign == 0) return null;
        return DateTime.SpecifyKind(local.AddTicks(micros * 10L).AddMinutes(-sign * offset), DateTimeKind.Utc);
    }

    /// <summary>A date as Windows PowerShell 5.1's ConvertTo-Json wrote it ("/Date(ms since 1970 UTC)/");
    /// no date: "" (a JSON null read as text, as before)</summary>
    public static string PsDate(DateTime? utc) =>
        utc is { } d ? $"/Date({(long)(d.ToUniversalTime() - DateTime.UnixEpoch).TotalMilliseconds})/" : "";

    /// <summary>A firewall profile's Enabled (GpoBoolean: 1 True, 0 False, 2 NotConfigured): unknown unless 0 or 1</summary>
    public static bool? GpoBoolean(long? value) => value switch { 1 => true, 0 => false, _ => null };

    /// <summary>Win32_EncryptableVolume.GetConversionStatus as Get-BitLockerVolume's VolumeStatus</summary>
    public static string? VolumeStatus(long? conversionStatus) => conversionStatus switch
    {
        0 => "FullyDecrypted", 1 => "FullyEncrypted", 2 => "EncryptionInProgress",
        3 => "DecryptionInProgress", 4 => "EncryptionSuspended", 5 => "DecryptionSuspended",
        null => null, _ => "Unknown",
    };

    /// <summary>Win32_EncryptableVolume.ProtectionStatus as Get-BitLockerVolume's ProtectionStatus</summary>
    public static string? ProtectionStatus(long? status) => status switch
    {
        0 => "Off", 1 => "On", 2 => "Unknown", null => null, _ => "Unknown",
    };

    /// <summary>Win32_EncryptableVolume.GetEncryptionMethod as Get-BitLockerVolume's EncryptionMethod</summary>
    public static string? EncryptionMethod(long? method) => method switch
    {
        0 => "None", 1 => "Aes128Diffuser", 2 => "Aes256Diffuser", 3 => "Aes128", 4 => "Aes256",
        5 => "Hardware", 6 => "XtsAes128", 7 => "XtsAes256", null => null, _ => "Unknown",
    };

    public const int ErrorInvalidFunction = 1;     // GetFirmwareEnvironmentVariableEx on a BIOS boot
    public const int ErrorEnvvarNotFound = 203;    // the variable does not exist
    public const int ErrorInsufficientBuffer = 122;

    /// <summary>The UEFI "SecureBoot" variable as Confirm-SecureBootUEFI answered: read (1 = on); a BIOS boot:
    /// not supported ("Not UEFI system"); not there: UEFI with Secure Boot off; anything else (no privilege):
    /// as the cmdlet's other errors were read before - supported, off</summary>
    public static SecurityProbes.SecureBootState SecureBoot(int lastError, byte? value) => lastError switch
    {
        0 => new SecurityProbes.SecureBootState(true, value == 1, null),
        ErrorInvalidFunction => new SecurityProbes.SecureBootState(false, false, "Not UEFI system"),
        _ => new SecurityProbes.SecureBootState(true, false, null),
    };

    /// <summary>The GUIDs the Secure Boot stores live under (UEFI spec): PK/KEK global, db/dbx image security</summary>
    public const string EfiGlobalVariable = "{8BE4DF61-93CA-11D2-AA0D-00E098032B8C}";
    public const string EfiImageSecurityDatabase = "{D719B2CB-3D3A-4596-A3BC-DAD00E67656F}";

    /// <summary>What Get-AppLockerPolicy -Effective -Xml answers without any AppLocker policy</summary>
    public const string EmptyAppLockerPolicy = "<AppLockerPolicy Version=\"1\" />";

    public static string StoreGuid(string store) => store is "db" or "dbx" ? EfiImageSecurityDatabase : EfiGlobalVariable;
}
