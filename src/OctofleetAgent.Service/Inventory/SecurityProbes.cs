using System.Text.Json;

namespace OctofleetAgent.Service.Inventory;

#region DTOs (the security inventory's Defender, firewall, BitLocker, TPM and AppLocker parts)
public class DefenderStatus
{
    public bool Available { get; set; }
    public bool? AntivirusEnabled { get; set; }
    public bool? AntispywareEnabled { get; set; }
    public bool? RealTimeProtectionEnabled { get; set; }
    public bool? BehaviorMonitorEnabled { get; set; }
    public bool? IoavProtectionEnabled { get; set; }
    public bool? NicProtectionEnabled { get; set; }
    public string? SignatureLastUpdated { get; set; }
    public string? SignatureVersion { get; set; }
    public string? EngineVersion { get; set; }
    public string? ProductVersion { get; set; }
    public string? LastQuickScan { get; set; }
    public string? LastFullScan { get; set; }
    public string? Error { get; set; }
}

public class FirewallProfile
{
    public string? Name { get; set; }
    /// <summary>null: the agent could not read the profile's state (unknown, not off)</summary>
    public bool? Enabled { get; set; }
}

public class FirewallResult
{
    public List<FirewallProfile> Profiles { get; set; } = new();
}

public class BitlockerVolume
{
    public string? MountPoint { get; set; }
    public string? VolumeStatus { get; set; }
    public string? ProtectionStatus { get; set; }
    public string? EncryptionMethod { get; set; }
}

public class BitlockerResult
{
    public bool Available { get; set; } = true;
    public string? Reason { get; set; }
    public List<BitlockerVolume> Volumes { get; set; } = new();
}

public class TpmInfo
{
    public bool Present { get; set; }
    public bool Ready { get; set; }
    public bool Enabled { get; set; }
    public bool Activated { get; set; }
    public bool Owned { get; set; }
    public string? ManufacturerId { get; set; }
    public string? ManufacturerIdTxt { get; set; }
    public string? ManufacturerVersion { get; set; }
    /// <summary>Win32_Tpm SpecVersion, e.g. "2.0, 0, 1.59"</summary>
    public string? SpecVersion { get; set; }
    public string? Error { get; set; }
}

public class AppLockerCollection
{
    /// <summary>Exe, Msi, Script, Dll, Appx</summary>
    public string? Type { get; set; }
    /// <summary>NotConfigured, Enabled, AuditOnly</summary>
    public string? EnforcementMode { get; set; }
    public int RuleCount { get; set; }
}

/// <summary>AppLocker effective policy (Get-AppLockerPolicy -Effective) and the Application Identity service.</summary>
public class AppLockerInfo
{
    public bool Available { get; set; }
    /// <summary>Rule collections in the effective policy; collections without rules may be left out</summary>
    public List<AppLockerCollection> Collections { get; set; } = new();
    /// <summary>AppIDSvc status (Running, Stopped, ...); null when the service does not exist</summary>
    public string? AppIdSvcStatus { get; set; }
    public string? Error { get; set; }
}
#endregion

/// <summary>
/// What the security inventory's Defender, firewall, BitLocker, TPM, Secure Boot and AppLocker parts give, and
/// the AppLocker policy's parsing. The parts are read inside the agent (<see cref="NativeSecurityProbes"/>:
/// WMI, UEFI variables, COM) - no PowerShell process per inventory any more (eight until 0.8.41, one in 0.8.42).
/// No Windows API here, so it is tested anywhere (tests/OctofleetAgent.SecurityProbes.Tests).
/// </summary>
public static class SecurityProbes
{
    /// <summary>A command's output and errors (AppLocker through PowerShell, when its COM object fails)</summary>
    public sealed record Part(string Out, string Err);

    /// <summary>The Secure Boot state as Confirm-SecureBootUEFI answered</summary>
    public sealed record SecureBootState(bool Supported, bool Enabled, string? Reason);

    /// <summary>Everything the parts give; Stores is null when they were not read (Secure Boot not supported)</summary>
    public sealed record Results(DefenderStatus Defender, FirewallResult Firewall, BitlockerResult Bitlocker, TpmInfo Tpm,
        SecureBootState SecureBoot, Dictionary<string, byte[]?>? Stores, List<string> StoreErrors, AppLockerInfo AppLocker);

    public const string StartFailed = "Failed to start PowerShell";

    /// <summary>The effective AppLocker policy XML: the rule collections; no XML: the first line of the error</summary>
    public static AppLockerInfo AppLocker(Part part, string? appIdSvcStatus, Action<string, string>? log = null)
    {
        var result = new AppLockerInfo { AppIdSvcStatus = appIdSvcStatus };
        try
        {
            if (string.IsNullOrWhiteSpace(part.Out))
            {
                result.Error = part.Err.Split('\n').Select(l => l.Trim()).FirstOrDefault(l => l.Length > 0) ?? "No AppLocker policy returned";
                return result;
            }
            result.Collections = ParseAppLockerPolicy(part.Out);
            result.Available = true;
        }
        catch (Exception ex)
        {
            log?.Invoke("appLocker", ex.Message);
            result.Error = ex.Message;
        }
        return result;
    }

    /// <summary>
    /// &lt;AppLockerPolicy&gt;&lt;RuleCollection Type="Exe" EnforcementMode="AuditOnly"&gt;&lt;FilePathRule/&gt;...
    /// Collections without rules are usually left out of the effective policy.
    /// </summary>
    public static List<AppLockerCollection> ParseAppLockerPolicy(string xml)
    {
        var doc = System.Xml.Linq.XDocument.Parse(xml.Trim());
        return doc.Root!.Elements()
            .Where(e => e.Name.LocalName == "RuleCollection")
            .Select(e => new AppLockerCollection
            {
                Type = (string?)e.Attribute("Type"),
                EnforcementMode = (string?)e.Attribute("EnforcementMode"),
                RuleCount = e.Elements().Count(r => r.Name.LocalName.EndsWith("Rule", StringComparison.Ordinal))
            })
            .ToList();
    }

    /// <summary>A firewall profile's Enabled from JSON: "True"/"False", a GpoBoolean number (1 True, 0 False) or a
    /// boolean; anything else (NotConfigured) is unknown</summary>
    public static bool? FirewallEnabled(JsonElement profile)
    {
        if (!profile.TryGetProperty("Enabled", out var value)) return null;
        return value.ValueKind switch
        {
            JsonValueKind.True => true,
            JsonValueKind.False => false,
            JsonValueKind.Number when value.TryGetInt64(out var n) => SecurityValues.GpoBoolean(n),
            JsonValueKind.String => value.GetString() switch { "True" or "1" => true, "False" or "0" => false, _ => null },
            _ => null,
        };
    }
}
