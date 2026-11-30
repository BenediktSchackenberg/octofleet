using System.Text.Json;

namespace OctofleetAgent.Service.Inventory;

#region DTOs (the security inventory's PowerShell parts)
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
/// The PowerShell parts of the security inventory in one process: Defender, firewall profiles, BitLocker
/// (with the WMI provider when the BitLocker module is missing), TPM, Secure Boot and its stores, and the
/// effective AppLocker policy. One powershell.exe per inventory instead of about eight (each start costs a
/// PowerShell runtime on the node). The script answers one JSON object with one key per part, each part
/// {out, err}: what that part wrote and the errors it raised, run in its own try/catch so a failing part
/// (no TPM, a BIOS boot, a missing module) gives its error and the others still come. The C# side reads each
/// part exactly as it read its own process's stdout and stderr before. No Windows API here, so the parsing
/// is tested anywhere (tests/OctofleetAgent.SecurityProbes.Tests).
/// </summary>
public static class SecurityProbes
{
    /// <summary>One part's output (its stdout before) and errors (its stderr before)</summary>
    public sealed record Part(string Out, string Err);

    /// <summary>The Secure Boot state from Confirm-SecureBootUEFI</summary>
    public sealed record SecureBootState(bool Supported, bool Enabled, string? Reason);

    /// <summary>Everything the parts give; Stores is null when they were not read (Secure Boot not supported)</summary>
    public sealed record Results(DefenderStatus Defender, FirewallResult Firewall, BitlockerResult Bitlocker, TpmInfo Tpm,
        SecureBootState SecureBoot, Dictionary<string, byte[]?>? Stores, List<string> StoreErrors, AppLockerInfo AppLocker);

    public const string StartFailed = "Failed to start PowerShell";

    /// <summary>The script, on one line (passed with -Command; only single quotes inside). Each part's pipeline is
    /// the command its own process ran before, unchanged.</summary>
    public static readonly string Script = string.Join("; ", new[]
    {
        "$ProgressPreference = 'SilentlyContinue'",
        // a part's output and error records, separately; a terminating error is its error too
        "function Part([scriptblock]$b) { try { $r = @(& $b 2>&1); " +
            "$e = @($r | Where-Object { $_ -is [System.Management.Automation.ErrorRecord] } | ForEach-Object { $_.ToString() }); " +
            "$o = @($r | Where-Object { $_ -isnot [System.Management.Automation.ErrorRecord] }); " +
            "[ordered]@{ out = [string]($o | Out-String); err = ($e -join [char]10) } } " +
            "catch { [ordered]@{ out = ''; err = $_.ToString() } } }",
        "$p = [ordered]@{}",
        "$p.defender = Part { Get-MpComputerStatus | ConvertTo-Json }",
        // the effective state (ActiveStore: Group Policy included), Enabled as text (a GpoBoolean enum)
        "$p.firewall = Part { Get-NetFirewallProfile -PolicyStore ActiveStore | Select-Object Name,@{n='Enabled';e={[string]$_.Enabled}} | ConvertTo-Json }",
        // the statuses are enums: as text
        "$p.bitlocker = Part { Get-BitLockerVolume | Select-Object MountPoint,@{n='VolumeStatus';e={[string]$_.VolumeStatus}},@{n='ProtectionStatus';e={[string]$_.ProtectionStatus}},@{n='EncryptionMethod';e={[string]$_.EncryptionMethod}} | ConvertTo-Json }",
        // no BitLocker module (e.g. Windows Server without the feature): the WMI provider manage-bde uses
        "if ($p.bitlocker.err -cmatch 'not recognized') { $p.bitlockerWmi = Part { Get-CimInstance -Namespace root/cimv2/Security/MicrosoftVolumeEncryption -ClassName Win32_EncryptableVolume -ErrorAction Stop | Select-Object @{n='MountPoint';e={$_.DriveLetter}},@{n='ProtectionStatus';e={@('Off','On','Unknown')[[int]$_.ProtectionStatus]}} | ConvertTo-Json } }",
        // Get-Tpm has no spec version; Win32_Tpm has it
        "$p.tpm = Part { $t = Get-Tpm; $c = Get-CimInstance -Namespace root/cimv2/Security/MicrosoftTpm -ClassName Win32_Tpm -ErrorAction SilentlyContinue; $t | Add-Member -NotePropertyName SpecVersion -NotePropertyValue $c.SpecVersion -PassThru | ConvertTo-Json }",
        "$p.secureBoot = Part { Confirm-SecureBootUEFI }",
        // the stores only where Secure Boot is supported (as before: not read on a BIOS boot); base64, one call each
        "if ($p.secureBoot.err -cnotmatch 'not supported') { $p.secureBootStores = Part { $o = [ordered]@{}; foreach ($s in 'PK','KEK','db','dbx') { " +
            "try { $o[$s] = [Convert]::ToBase64String((Get-SecureBootUEFI -Name $s).Bytes) } " +
            "catch { $o[$s] = $null; $o[$s + 'Error'] = $_.Exception.Message } }; $o | ConvertTo-Json -Compress } }",
        "$p.appLocker = Part { Get-AppLockerPolicy -Effective -Xml }",
        "$p | ConvertTo-Json -Compress -Depth 3",
    });

    /// <summary>The script's answer: each part by name ({out, err}; a missing value is empty)</summary>
    public static Dictionary<string, Part> Split(string stdout)
    {
        using var json = JsonDocument.Parse(stdout);
        var parts = new Dictionary<string, Part>(StringComparer.Ordinal);
        foreach (var prop in json.RootElement.EnumerateObject())
        {
            string Text(string name) =>
                prop.Value.ValueKind == JsonValueKind.Object && prop.Value.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String
                    ? v.GetString() ?? "" : "";
            parts[prop.Name] = new Part(Text("out"), Text("err"));
        }
        return parts;
    }

    /// <summary>All parts read from the script's answer. No answer at all (PowerShell itself failed): every part
    /// as its own process with no output and that error. <paramref name="log"/> gets (part, message) where the
    /// collectors logged before.</summary>
    public static Results Parse(string stdout, string stderr, string? appIdSvcStatus, Action<string, string>? log = null)
    {
        var parts = string.IsNullOrWhiteSpace(stdout) ? new Dictionary<string, Part>() : Split(stdout);
        var missing = new Part("", string.IsNullOrWhiteSpace(stdout) ? stderr ?? "" : "");
        Part Get(string name) => parts.TryGetValue(name, out var part) ? part : missing;
        var secureBoot = SecureBoot(Get("secureBoot"), log);
        var storeErrors = new List<string>();
        var stores = secureBoot.Supported ? SecureBootStores(Get("secureBootStores"), storeErrors) : null;
        return new Results(Defender(Get("defender"), log), Firewall(Get("firewall"), log),
            Bitlocker(Get("bitlocker"), parts.TryGetValue("bitlockerWmi", out var wmi) ? wmi : null, log),
            Tpm(Get("tpm"), log), secureBoot, stores, storeErrors, AppLocker(Get("appLocker"), appIdSvcStatus, log));
    }

    /// <summary>What each part gave when the one process failed as a whole: as a part's own process failing before -
    /// not started (<paramref name="error"/> null) or an exception (time limit)</summary>
    public static Results Failed(string? error, string? appIdSvcStatus) => new(
        new DefenderStatus { Error = error ?? StartFailed },
        new FirewallResult(),
        new BitlockerResult(),
        new TpmInfo { Error = error ?? StartFailed },
        new SecureBootState(false, false, null),
        null, new List<string>(),
        new AppLockerInfo { AppIdSvcStatus = appIdSvcStatus, Error = error ?? StartFailed });

    public static DefenderStatus Defender(Part part, Action<string, string>? log = null)
    {
        try
        {
            if (string.IsNullOrEmpty(part.Out)) return new DefenderStatus { Available = false };
            using var json = JsonDocument.Parse(part.Out);
            var root = json.RootElement;
            return new DefenderStatus
            {
                Available = true,
                AntivirusEnabled = GetBoolProp(root, "AntivirusEnabled"),
                AntispywareEnabled = GetBoolProp(root, "AntispywareEnabled"),
                RealTimeProtectionEnabled = GetBoolProp(root, "RealTimeProtectionEnabled"),
                BehaviorMonitorEnabled = GetBoolProp(root, "BehaviorMonitorEnabled"),
                IoavProtectionEnabled = GetBoolProp(root, "IoavProtectionEnabled"),
                NicProtectionEnabled = GetBoolProp(root, "NISEnabled"),
                SignatureLastUpdated = GetStringProp(root, "AntivirusSignatureLastUpdated"),
                SignatureVersion = GetStringProp(root, "AntivirusSignatureVersion"),
                EngineVersion = GetStringProp(root, "AMEngineVersion"),
                ProductVersion = GetStringProp(root, "AMProductVersion"),
                LastQuickScan = GetStringProp(root, "QuickScanEndTime"),
                LastFullScan = GetStringProp(root, "FullScanEndTime")
            };
        }
        catch (Exception ex)
        {
            log?.Invoke("defender", ex.Message);
            return new DefenderStatus { Error = ex.Message };
        }
    }

    public static FirewallResult Firewall(Part part, Action<string, string>? log = null)
    {
        var result = new FirewallResult();
        try
        {
            var output = part.Out;
            if (string.IsNullOrEmpty(output)) return result;
            // a single profile comes as an object, several as an array
            if (output.TrimStart().StartsWith("["))
            {
                var profiles = JsonSerializer.Deserialize<List<JsonElement>>(output);
                if (profiles != null)
                    foreach (var p in profiles)
                        result.Profiles.Add(new FirewallProfile { Name = GetStringProp(p, "Name"), Enabled = FirewallEnabled(p) });
            }
            else
            {
                var p = JsonSerializer.Deserialize<JsonElement>(output);
                result.Profiles.Add(new FirewallProfile { Name = GetStringProp(p, "Name"), Enabled = FirewallEnabled(p) });
            }
        }
        catch (Exception ex)
        {
            log?.Invoke("firewall", ex.Message);
        }
        return result;
    }

    /// <summary>Get-BitLockerVolume; when its module is missing (the error says "not recognized") the WMI part</summary>
    public static BitlockerResult Bitlocker(Part part, Part? wmi, Action<string, string>? log = null)
    {
        var result = new BitlockerResult();
        try
        {
            if (!string.IsNullOrEmpty(part.Err) && part.Err.Contains("not recognized"))
                return BitlockerWmi(wmi ?? new Part("", ""), log);
            var output = part.Out;
            if (string.IsNullOrEmpty(output)) return result;
            if (output.TrimStart().StartsWith("["))
            {
                var volumes = JsonSerializer.Deserialize<List<JsonElement>>(output);
                if (volumes != null)
                    foreach (var v in volumes) result.Volumes.Add(Volume(v));
            }
            else
            {
                result.Volumes.Add(Volume(JsonSerializer.Deserialize<JsonElement>(output)));
            }
        }
        catch (Exception ex)
        {
            log?.Invoke("bitlocker", ex.Message);
        }
        return result;

        static BitlockerVolume Volume(JsonElement v) => new()
        {
            MountPoint = GetStringProp(v, "MountPoint"),
            VolumeStatus = GetStringProp(v, "VolumeStatus"),
            ProtectionStatus = GetStringProp(v, "ProtectionStatus"),
            EncryptionMethod = GetStringProp(v, "EncryptionMethod")
        };
    }

    /// <summary>Win32_EncryptableVolume; nothing there: BitLocker is not installed</summary>
    public static BitlockerResult BitlockerWmi(Part part, Action<string, string>? log = null)
    {
        var result = new BitlockerResult();
        try
        {
            if (string.IsNullOrWhiteSpace(part.Out))
            {
                result.Available = false;
                result.Reason = "BitLocker is not installed";
                return result;
            }
            var json = JsonSerializer.Deserialize<JsonElement>(part.Out);
            foreach (var v in json.ValueKind == JsonValueKind.Array ? json.EnumerateArray() : new[] { json }.AsEnumerable())
                result.Volumes.Add(new BitlockerVolume { MountPoint = GetStringProp(v, "MountPoint"), ProtectionStatus = GetStringProp(v, "ProtectionStatus") });
        }
        catch (Exception ex)
        {
            log?.Invoke("bitlockerWmi", ex.Message);
            result.Available = false;
            result.Reason = "BitLocker is not installed";
        }
        return result;
    }

    public static TpmInfo Tpm(Part part, Action<string, string>? log = null)
    {
        try
        {
            if (!string.IsNullOrEmpty(part.Err) && part.Err.Contains("not recognized")) return new TpmInfo { Present = false };
            if (string.IsNullOrEmpty(part.Out)) return new TpmInfo { Present = false };
            using var json = JsonDocument.Parse(part.Out);
            var root = json.RootElement;
            return new TpmInfo
            {
                Present = GetBoolProp(root, "TpmPresent") ?? false,
                Ready = GetBoolProp(root, "TpmReady") ?? false,
                Enabled = GetBoolProp(root, "TpmEnabled") ?? false,
                Activated = GetBoolProp(root, "TpmActivated") ?? false,
                Owned = GetBoolProp(root, "TpmOwned") ?? false,
                ManufacturerId = GetStringProp(root, "ManufacturerId"),
                ManufacturerIdTxt = GetStringProp(root, "ManufacturerIdTxt"),
                ManufacturerVersion = GetStringProp(root, "ManufacturerVersion"),
                SpecVersion = GetStringProp(root, "SpecVersion")
            };
        }
        catch (Exception ex)
        {
            log?.Invoke("tpm", ex.Message);
            return new TpmInfo { Error = ex.Message };
        }
    }

    /// <summary>Confirm-SecureBootUEFI: "True"/"False", or an error on a BIOS boot (not supported)</summary>
    public static SecureBootState SecureBoot(Part part, Action<string, string>? log = null)
    {
        try
        {
            var output = part.Out.Trim();
            var error = part.Err;
            if (!string.IsNullOrEmpty(error))
            {
                if (error.Contains("not supported")) return new SecureBootState(false, false, "Not UEFI system");
                if (error.Contains("Cmdlet not supported")) return new SecureBootState(false, false, "Cmdlet not available");
            }
            return new SecureBootState(true, output.Equals("True", StringComparison.OrdinalIgnoreCase), null);
        }
        catch (Exception ex)
        {
            log?.Invoke("secureBoot", ex.Message);
            return new SecureBootState(false, false, null);
        }
    }

    /// <summary>The Secure Boot stores (PK, KEK, db, dbx) from their base64 (EFI_SIGNATURE_LISTs as
    /// Get-SecureBootUEFI returns them, decoded byte for byte); a store that could not be read is null and
    /// its error goes to <paramref name="errors"/>.</summary>
    public static Dictionary<string, byte[]?> SecureBootStores(Part part, List<string> errors)
    {
        var stores = new Dictionary<string, byte[]?> { ["PK"] = null, ["KEK"] = null, ["db"] = null, ["dbx"] = null };
        try
        {
            if (!string.IsNullOrWhiteSpace(part.Out))
            {
                using var json = JsonDocument.Parse(part.Out);
                foreach (var store in stores.Keys.ToList())
                {
                    if (json.RootElement.TryGetProperty(store, out var value) && value.ValueKind == JsonValueKind.String)
                        stores[store] = Convert.FromBase64String(value.GetString()!);
                    if (json.RootElement.TryGetProperty(store + "Error", out var error) && error.ValueKind == JsonValueKind.String)
                        errors.Add($"{store}: {error.GetString()}");
                }
            }
        }
        catch (Exception ex)
        {
            errors.Add($"Get-SecureBootUEFI: {ex.Message}");
        }
        return stores;
    }

    /// <summary>Get-AppLockerPolicy -Effective -Xml: the rule collections; no XML (no AppLocker module on this
    /// edition): the first line of the error</summary>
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

    /// <summary>A firewall profile's Enabled: "True"/"False" as sent now, a GpoBoolean number (1 True, 0 False)
    /// or a boolean from older output; anything else (NotConfigured) is unknown</summary>
    public static bool? FirewallEnabled(JsonElement profile)
    {
        if (!profile.TryGetProperty("Enabled", out var value)) return null;
        return value.ValueKind switch
        {
            JsonValueKind.True => true,
            JsonValueKind.False => false,
            JsonValueKind.Number when value.TryGetInt32(out var n) => n == 1 ? true : n == 0 ? false : null,
            JsonValueKind.String => value.GetString() switch { "True" or "1" => true, "False" or "0" => false, _ => null },
            _ => null,
        };
    }

    public static bool? GetBoolProp(JsonElement element, string name)
    {
        if (element.TryGetProperty(name, out var prop))
        {
            if (prop.ValueKind == JsonValueKind.True) return true;
            if (prop.ValueKind == JsonValueKind.False) return false;
        }
        return null;
    }

    public static string? GetStringProp(JsonElement element, string name)
    {
        if (element.TryGetProperty(name, out var prop))
        {
            if (prop.ValueKind == JsonValueKind.String)
                return prop.GetString();
            if (prop.ValueKind == JsonValueKind.Number)
                return prop.GetInt32().ToString();
            return prop.ToString();
        }
        return null;
    }
}
