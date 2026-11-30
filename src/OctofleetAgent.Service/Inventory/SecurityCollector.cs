using System.Diagnostics;
using Microsoft.Win32;
using System.Management;
using System.Text.Json;

namespace OctofleetAgent.Service.Inventory;

#region DTOs
public class AntivirusProduct
{
    public string? Name { get; set; }
    public bool Enabled { get; set; }
    public bool UpToDate { get; set; }
    public uint ProductState { get; set; }
    public string? PathToSignedProductExe { get; set; }
}

public class AntivirusResult
{
    public List<AntivirusProduct> Products { get; set; } = new();
    public DefenderStatus? WindowsDefender { get; set; }
}

public class UacInfo
{
    public bool Enabled { get; set; }
    public int ConsentPromptBehavior { get; set; }
    public bool SecureDesktopPrompt { get; set; }
    public string? Error { get; set; }
}

public class SecureBootInfo
{
    public bool Supported { get; set; }
    public bool Enabled { get; set; }
    public string? Reason { get; set; }
    /// <summary>The 2011 -> 2023 certificate rollout (UEFI only): firmware stores, servicing state, boot manager</summary>
    public SecureBootCertificatesInfo? Certificates { get; set; }
}

// E1-07: Local Admin Info
public class LocalAdminInfo
{
    public string? Name { get; set; }
    public string? Domain { get; set; }
    public string? AccountType { get; set; }  // User, Group
    public string? Sid { get; set; }
    public bool IsBuiltIn { get; set; }
}

public class LocalAdminsResult
{
    public int Count { get; set; }
    public List<LocalAdminInfo> Members { get; set; } = new();
    public string? Error { get; set; }
}

/// <summary>
/// Win32_DeviceGuard (root\Microsoft\Windows\DeviceGuard) as reported; the server turns the numbers into
/// off/audit/enforced (App Control) and the VBS state. Null values: the class or property is missing.
/// </summary>
public class DeviceGuardInfo
{
    public bool Available { get; set; }
    /// <summary>App Control kernel mode: 0 off, 1 audit, 2 enforced</summary>
    public int? CodeIntegrityPolicyEnforcementStatus { get; set; }
    /// <summary>App Control user mode: 0 off, 1 audit, 2 enforced</summary>
    public int? UsermodeCodeIntegrityPolicyEnforcementStatus { get; set; }
    /// <summary>0 not enabled, 1 enabled but not running, 2 running</summary>
    public int? VirtualizationBasedSecurityStatus { get; set; }
    /// <summary>1 Credential Guard, 2 memory integrity (HVCI), 3 System Guard Secure Launch, ...</summary>
    public List<int>? SecurityServicesConfigured { get; set; }
    public List<int>? SecurityServicesRunning { get; set; }
    public string? Error { get; set; }
}

public class AppControlPolicy
{
    public string? PolicyId { get; set; }
    public string? BasePolicyId { get; set; }
    public string? FriendlyName { get; set; }
    public string? Version { get; set; }
    public bool? IsSystemPolicy { get; set; }
    public bool? IsSignedPolicy { get; set; }
    public bool? IsEnforced { get; set; }
}

/// <summary>App Control for Business (WDAC): active policies and the vulnerable driver blocklist.</summary>
public class AppControlInfo
{
    /// <summary>"citool" (CiTool --list-policies), "files" (CiPolicies\Active, ids only) or null (unknown)</summary>
    public string? PolicySource { get; set; }
    public List<AppControlPolicy>? Policies { get; set; }
    /// <summary>HKLM\SYSTEM\CurrentControlSet\Control\CI\Config VulnerableDriverBlocklistEnable; null when not set</summary>
    public int? VulnerableDriverBlocklistEnable { get; set; }
    public string? Error { get; set; }
}

public class SecurityResult
{
    public AntivirusResult Antivirus { get; set; } = new();
    public FirewallResult Firewall { get; set; } = new();
    public BitlockerResult Bitlocker { get; set; } = new();
    public TpmInfo Tpm { get; set; } = new();
    public UacInfo Uac { get; set; } = new();
    public SecureBootInfo SecureBoot { get; set; } = new();
    public LocalAdminsResult LocalAdmins { get; set; } = new();  // E1-07
    public DeviceGuardInfo DeviceGuard { get; set; } = new();
    public AppControlInfo AppControl { get; set; } = new();
    public AppLockerInfo AppLocker { get; set; } = new();
    public AuditInfo Audit { get; set; } = new();
    /// <summary>Windows LAPS / legacy Microsoft LAPS policy (registry only, LapsPolicy.cs)</summary>
    public LapsInfo Laps { get; set; } = new();
}

/// <summary>Process creation auditing (Security event 4688) and where the process monitor takes process
/// starts from; null: unknown</summary>
public class AuditInfo
{
    public bool? ProcessCreation { get; set; }
    public bool? CommandLine { get; set; }
    /// <summary>"audit4688", "processTrace", "wmi"; null when the process monitor is off</summary>
    public string? ProcessMonitorSource { get; set; }
}
#endregion

/// <summary>
/// Collects security information: AV, Firewall, BitLocker, TPM
/// </summary>
public static class SecurityCollector
{
    private static readonly Serilog.ILogger Log = Serilog.Log.ForContext(typeof(SecurityCollector));

    public static async Task<SecurityResult> CollectAsync()
    {
        var result = new SecurityResult();

        // Defender, firewall, BitLocker, TPM, Secure Boot and AppLocker inside the agent (NativeSecurityProbes),
        // next to the other WMI and registry checks
        var probes = Task.Run(RunProbes);
        var tasks = new List<Task>
        {
            Task.Run(async () => result.Antivirus = GetAntivirusInfo(await probes)),
            Task.Run(async () =>
            {
                var p = await probes;
                result.Firewall = p.Firewall;
                result.Bitlocker = p.Bitlocker;
                result.Tpm = p.Tpm;
                result.SecureBoot = SecureBootInfoFrom(p);
                result.AppLocker = p.AppLocker;
            }),
            Task.Run(() => result.Uac = GetUacInfo()),
            Task.Run(() => result.LocalAdmins = GetLocalAdmins()),  // E1-07
            Task.Run(() => result.DeviceGuard = GetDeviceGuardInfo()),
            Task.Run(() => result.AppControl = GetAppControlInfo()),
            Task.Run(() => result.Laps = GetLapsInfo()),
            Task.Run(() => result.Audit = new AuditInfo
            {
                ProcessCreation = OctofleetAgent.Service.Security.AuditPolicy.ProcessCreationAudited(),
                CommandLine = OctofleetAgent.Service.Security.AuditPolicy.CommandLineIncluded(),
                ProcessMonitorSource = OctofleetAgent.Service.Security.AuditPolicy.ProcessMonitorSource,
            })
        };

        await Task.WhenAll(tasks);

        return result;
    }

    /// <summary>The LAPS policy from the registry: the Windows LAPS roots, the legacy policy and whether the
    /// legacy client side extension is installed (its registered DLL exists). No WMI, no PowerShell, and
    /// never a password (the state key and Active Directory are not read).</summary>
    private static LapsInfo GetLapsInfo()
    {
        try
        {
            var keys = new Dictionary<string, IReadOnlyDictionary<string, object?>?>();
            foreach (var (path, _) in LapsPolicy.WindowsLapsRoots) keys[path] = ReadRegistryValues(path);
            keys[LapsPolicy.LegacyRoot] = ReadRegistryValues(LapsPolicy.LegacyRoot);
            var dll = LapsPolicy.Text(ReadRegistryValues(LapsPolicy.LegacyCseKey), "DllName");
            var cseInstalled = dll != null && File.Exists(Environment.ExpandEnvironmentVariables(dll));
            return LapsPolicy.FromRegistry(keys, cseInstalled);
        }
        catch (Exception ex)
        {
            Log.Debug("LAPS policy not readable: {Error}", ex.Message);
            return new LapsInfo { State = "unknown", Error = ex.Message };
        }
    }

    /// <summary>The values of HKLM\<paramref name="path"/> by name (case-insensitive, as the registry); null
    /// when the key does not exist</summary>
    private static IReadOnlyDictionary<string, object?>? ReadRegistryValues(string path)
    {
        using var key = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(path);
        if (key == null) return null;
        var values = new Dictionary<string, object?>(StringComparer.OrdinalIgnoreCase);
        foreach (var name in key.GetValueNames()) values[name] = key.GetValue(name);
        return values;
    }

    /// <summary>The parts inside the agent (WMI, UEFI variables, COM); each part fails on its own</summary>
    private static SecurityProbes.Results RunProbes() => NativeSecurityProbes.Collect(GetServiceStatus("AppIDSvc"), LogProbe);

    /// <summary>The log lines each part wrote when it ran in its own process</summary>
    private static void LogProbe(string part, string error)
    {
        switch (part)
        {
            case "defender": Log.Debug("Defender status not available: {Error}", error); break;
            case "firewall": Log.Warning("Firewall profiles not readable: {Error}", error); break;
            case "bitlocker": Log.Warning("BitLocker volumes not readable: {Error}", error); break;
            case "bitlockerWmi": Log.Debug("BitLocker WMI provider not available: {Error}", error); break;
            case "tpm": Log.Debug("TPM not readable: {Error}", error); break;
            case "secureBoot": Log.Debug("Secure Boot not supported or not readable: {Error}", error); break;
            case "appLocker": Log.Warning("AppLocker policy not readable: {Error}", error); break;
            default: Log.Debug("{Part}: {Error}", part, error); break;
        }
    }

    // Kept for the inventory tests (SecurityProbes has the rules)
    internal static List<AppLockerCollection> ParseAppLockerPolicy(string xml) => SecurityProbes.ParseAppLockerPolicy(xml);
    public static bool? FirewallEnabled(JsonElement profile) => SecurityProbes.FirewallEnabled(profile);

    private static AntivirusResult GetAntivirusInfo(SecurityProbes.Results probes)
    {
        var result = new AntivirusResult();

        try
        {
            // Try Windows Security Center first (Win10+)
            using var searcher = Wmi.Searcher(
                @"root\SecurityCenter2",
                "SELECT * FROM AntiVirusProduct");

            foreach (ManagementObject obj in searcher.Get())
            {
                var state = Convert.ToUInt32(obj["productState"] ?? 0);
                var enabled = ((state >> 12) & 0xF) == 1;
                var upToDate = ((state >> 4) & 0xF) == 0;

                result.Products.Add(new AntivirusProduct
                {
                    Name = obj["displayName"]?.ToString(),
                    Enabled = enabled,
                    UpToDate = upToDate,
                    ProductState = state,
                    PathToSignedProductExe = obj["pathToSignedProductExe"]?.ToString()
                });
            }

            // Also try Windows Defender specific
            result.WindowsDefender = probes.Defender;
        }
        catch (Exception ex)
        {
            // Security Center not available (e.g. Windows Server)
            Log.Debug("Antivirus: Security Center (SecurityCenter2) not available: {Error}", ex.Message);
        }

        return result;
    }

    private static UacInfo GetUacInfo()
    {
        try
        {
            using var key = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(
                @"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System");
            
            if (key == null) return new UacInfo { Error = "Cannot read UAC settings" };

            var enableLUA = key.GetValue("EnableLUA");
            var consentPrompt = key.GetValue("ConsentPromptBehaviorAdmin");
            var secureDesktop = key.GetValue("PromptOnSecureDesktop");

            return new UacInfo
            {
                Enabled = enableLUA != null && Convert.ToInt32(enableLUA) == 1,
                ConsentPromptBehavior = consentPrompt != null ? Convert.ToInt32(consentPrompt) : -1,
                SecureDesktopPrompt = secureDesktop != null && Convert.ToInt32(secureDesktop) == 1
            };
        }
        catch (Exception ex)
        {
            Log.Warning("UAC settings not readable: {Error}", ex.Message);
            return new UacInfo { Error = ex.Message };
        }
    }

    /// <summary>Confirm-SecureBootUEFI's state; where Secure Boot is supported its stores and certificates</summary>
    private static SecureBootInfo SecureBootInfoFrom(SecurityProbes.Results probes)
    {
        var state = probes.SecureBoot;
        if (!state.Supported) return new SecureBootInfo { Supported = false, Reason = state.Reason };
        return new SecureBootInfo
        {
            Supported = true,
            Enabled = state.Enabled,
            Certificates = GetSecureBootCertificates(probes.Stores, probes.StoreErrors),
        };
    }

    // The Secure Boot stores as Get-SecureBootUEFI returns them (EFI_SIGNATURE_LISTs, base64 in one call),
    // Windows' servicing state of the 2023 rollout from the registry, and the signer of the boot manager the
    // OS keeps for the ESP. Read only: the agent never sets AvailableUpdates and never mounts the ESP.
    private static SecureBootCertificatesInfo GetSecureBootCertificates(Dictionary<string, byte[]?>? read, List<string> errors)
    {
        var info = new SecureBootCertificatesInfo();
        // the stores as the PowerShell part read them (SecurityProbes.SecureBootStores; byte for byte)
        var stores = read ?? new Dictionary<string, byte[]?> { ["PK"] = null, ["KEK"] = null, ["db"] = null, ["dbx"] = null };
        info.Errors.AddRange(errors);
        SecureBootCertificates.Evaluate(info, stores);

        try
        {
            using var key = Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Control\SecureBoot");
            info.AvailableUpdates = AsLong(key?.GetValue("AvailableUpdates"));
            using var servicing = key?.OpenSubKey("Servicing");
            info.UefiCa2023Status = servicing?.GetValue("UEFICA2023Status") as string;
            info.UefiCa2023Error = AsLong(servicing?.GetValue("UEFICA2023Error"));
            info.WindowsUefiCa2023Capable = AsLong(servicing?.GetValue("WindowsUEFICA2023Capable"));
            info.ConfidenceLevel = servicing?.GetValue("ConfidenceLevel") as string;
        }
        catch (Exception ex)
        {
            info.Errors.Add($"registry: {ex.Message}");
        }

        // The boot manager that boots: the one on the ESP, read through its volume GUID path - no drive letter,
        // no mountvol (the agent runs as SYSTEM, which may read it). Only when that fails the copies Windows
        // keeps: boot\EFI_EX (the 2023 one, once staged) and boot\EFI (the 2011 one stays there).
        var windows = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
        var candidates = new List<(string Label, string Path)>();
        var esp = EspVolumePath();
        if (esp != null)
            candidates.Add(("ESP: EFI\\Microsoft\\Boot\\bootmgfw.efi", System.IO.Path.Combine(esp, "EFI", "Microsoft", "Boot", "bootmgfw.efi")));
        candidates.Add(("boot\\EFI_EX\\bootmgfw_EX.efi", System.IO.Path.Combine(windows, "boot", "EFI_EX", "bootmgfw_EX.efi")));
        candidates.Add(("boot\\EFI\\bootmgfw.efi", System.IO.Path.Combine(windows, "boot", "EFI", "bootmgfw.efi")));
        var tried = new List<string>();
        foreach (var (label, bootManager) in candidates)
        {
            try
            {
                var bytes = File.ReadAllBytes(bootManager);
                var version = FileVersionInfo.GetVersionInfo(bootManager).FileVersion?.Split(' ')[0];
                // the signatures embedded in the file (not the catalog Windows checks system files against)
                info.BootManager = SecureBootCertificates.BootManager(version, SecureBootCertificates.SignatureIssuers(bytes));
                info.BootManager.Path = label;
                if (tried.Count > 0) info.BootManager.Error = "not readable: " + string.Join("; ", tried);
                break;
            }
            catch (Exception ex)
            {
                tried.Add($"{label} ({ex.Message})");
            }
        }
        if (info.BootManager == null && tried.Count > 0)
            info.BootManager = new SecureBootBootManager { Error = "not readable: " + string.Join("; ", tried) };
        return info;
    }

    /// <summary>The EFI system partition's volume path (\\?\Volume{...}\): Win32_Volume.SystemVolume is the ESP on UEFI</summary>
    private static string? EspVolumePath()
    {
        try
        {
            using var searcher = Wmi.Searcher(@"root\cimv2", "SELECT DeviceID FROM Win32_Volume WHERE SystemVolume = TRUE");
            foreach (System.Management.ManagementObject volume in searcher.Get())
            {
                var id = volume["DeviceID"] as string;
                if (!string.IsNullOrEmpty(id)) return id;
            }
        }
        catch
        {
            // no WMI answer: the copies below are read instead
        }
        return null;
    }

    private static long? AsLong(object? value) => value switch
    {
        int i => (uint)i,   // REG_DWORD comes back as a signed int
        long l => l,
        _ => null,
    };

    // App Control for Business (WDAC) and VBS/HVCI/Credential Guard share Win32_DeviceGuard. Every probe below
    // fails soft: a missing class (older Windows), a missing tool or no access leaves its fields null ("unknown").
    private static DeviceGuardInfo GetDeviceGuardInfo()
    {
        try
        {
            using var searcher = Wmi.Searcher(@"root\Microsoft\Windows\DeviceGuard", "SELECT * FROM Win32_DeviceGuard");
            foreach (ManagementObject obj in searcher.Get())
            {
                return new DeviceGuardInfo
                {
                    Available = true,
                    CodeIntegrityPolicyEnforcementStatus = WmiInt(obj, "CodeIntegrityPolicyEnforcementStatus"),
                    UsermodeCodeIntegrityPolicyEnforcementStatus = WmiInt(obj, "UsermodeCodeIntegrityPolicyEnforcementStatus"),
                    VirtualizationBasedSecurityStatus = WmiInt(obj, "VirtualizationBasedSecurityStatus"),
                    SecurityServicesConfigured = WmiInts(obj, "SecurityServicesConfigured"),
                    SecurityServicesRunning = WmiInts(obj, "SecurityServicesRunning")
                };
            }
            return new DeviceGuardInfo { Error = "Win32_DeviceGuard returned no instance" };
        }
        catch (Exception ex)
        {
            Log.Debug("Device Guard (Win32_DeviceGuard) not readable: {Error}", ex.Message);
            return new DeviceGuardInfo { Error = ex.Message };
        }
    }

    private static int? WmiInt(ManagementBaseObject obj, string name)
    {
        try { return obj[name] is { } value ? Convert.ToInt32(value) : null; }
        catch { return null; }  // property missing on this Windows version
    }

    private static List<int>? WmiInts(ManagementBaseObject obj, string name)
    {
        try { return obj[name] is Array values ? values.Cast<object>().Select(Convert.ToInt32).ToList() : null; }
        catch { return null; }
    }

    private static AppControlInfo GetAppControlInfo()
    {
        var result = new AppControlInfo();
        try
        {
            using var key = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Control\CI\Config");
            if (key?.GetValue("VulnerableDriverBlocklistEnable") is int blocklist)
                result.VulnerableDriverBlocklistEnable = blocklist;
        }
        catch (Exception ex)
        {
            // not readable: stays unknown
            Log.Debug("App Control: VulnerableDriverBlocklistEnable not readable: {Error}", ex.Message);
        }

        string? ciToolError = null;
        try
        {
            var policies = GetPoliciesFromCiTool();
            if (policies != null)
            {
                result.Policies = policies;
                result.PolicySource = "citool";
                return result;
            }
        }
        catch (Exception ex)
        {
            ciToolError = $"CiTool: {ex.Message}";  // e.g. timed out - fall back to the policy files
            Log.Debug("App Control: {Error}; reading the policy files", ciToolError);
        }

        try
        {
            // Multiple-policy format: one {PolicyId}.cip per active policy (no names without CiTool)
            var active = Path.Combine(Environment.SystemDirectory, "CodeIntegrity", "CiPolicies", "Active");
            if (Directory.Exists(active))
            {
                result.Policies = Directory.GetFiles(active, "*.cip")
                    .Select(f => new AppControlPolicy { PolicyId = Path.GetFileNameWithoutExtension(f) })
                    .OrderBy(p => p.PolicyId, StringComparer.OrdinalIgnoreCase)
                    .ToList();
                result.PolicySource = "files";
            }
            else
            {
                result.Error = ciToolError;
            }
        }
        catch (Exception ex)
        {
            Log.Warning("App Control policies not readable: {Error}", ciToolError ?? ex.Message);
            result.Error = ciToolError ?? ex.Message;
        }
        return result;
    }

    /// <summary>The active policies from CiTool (Windows 11 22H2, Server 2025); null without CiTool or on failure.</summary>
    private static List<AppControlPolicy>? GetPoliciesFromCiTool()
    {
        var ciTool = Path.Combine(Environment.SystemDirectory, "CiTool.exe");
        if (!File.Exists(ciTool)) return null;

        // CiTool can wait for input ("press any key"): closed stdin and a time limit
        var psi = new ProcessStartInfo { FileName = ciTool, Arguments = "--list-policies --json", RedirectStandardInput = true };
        var run = ProcessRunner.Run(psi, TimeSpan.FromSeconds(30));
        return run == null ? null : ParseCiToolPolicies(run.Stdout);
    }

    /// <summary>
    /// CiTool --list-policies --json: {"Policies":[{"PolicyID", "BasePolicyID", "FriendlyName", "VersionString",
    /// "IsSystemPolicy", "IsSignedPolicy", "IsEnforced", ...}], "OperationResult": 0}. Null when it reports a failure.
    /// </summary>
    internal static List<AppControlPolicy>? ParseCiToolPolicies(string output)
    {
        int start = output.IndexOf('{'), end = output.LastIndexOf('}');
        if (start < 0 || end < start) return null;
        using var json = JsonDocument.Parse(output[start..(end + 1)]);
        var root = json.RootElement;
        if (TryProp(root, "OperationResult", out var operation) && operation.ValueKind == JsonValueKind.Number && operation.GetInt64() != 0)
            return null;
        if (!TryProp(root, "Policies", out var policies) || policies.ValueKind != JsonValueKind.Array) return null;

        return policies.EnumerateArray().Select(p => new AppControlPolicy
        {
            PolicyId = PropText(p, "PolicyID"),
            BasePolicyId = PropText(p, "BasePolicyID"),
            FriendlyName = PropText(p, "FriendlyName"),
            Version = PropText(p, "VersionString") ?? PropText(p, "Version"),
            IsSystemPolicy = PropBool(p, "IsSystemPolicy"),
            IsSignedPolicy = PropBool(p, "IsSignedPolicy"),
            IsEnforced = PropBool(p, "IsEnforced")
        }).ToList();
    }

    private static string? GetServiceStatus(string name)
    {
        try
        {
            using var service = new System.ServiceProcess.ServiceController(name);
            return service.Status.ToString();
        }
        catch
        {
            return null;  // service does not exist (or no access)
        }
    }

    private static bool TryProp(JsonElement element, string name, out JsonElement value)
    {
        if (element.ValueKind == JsonValueKind.Object)
        {
            foreach (var prop in element.EnumerateObject())
            {
                if (prop.Name.Equals(name, StringComparison.OrdinalIgnoreCase))
                {
                    value = prop.Value;
                    return true;
                }
            }
        }
        value = default;
        return false;
    }

    private static string? PropText(JsonElement element, string name) =>
        TryProp(element, name, out var value) && value.ValueKind is JsonValueKind.String or JsonValueKind.Number
            ? value.ToString()
            : null;

    private static bool? PropBool(JsonElement element, string name) =>
        TryProp(element, name, out var value) && value.ValueKind is JsonValueKind.True or JsonValueKind.False
            ? value.GetBoolean()
            : null;

    // E1-07: Get local administrators group members
    private static LocalAdminsResult GetLocalAdmins()
    {
        var result = new LocalAdminsResult();
        
        try
        {
            // Use WMI to get members of local Administrators group
            // Win32_GroupUser links groups to users
            using var searcher = Wmi.Searcher(
                "SELECT * FROM Win32_GroupUser WHERE GroupComponent=\"Win32_Group.Domain='" + 
                Environment.MachineName + "',Name='Administrators'\"");

            foreach (ManagementObject obj in searcher.Get())
            {
                var partComponent = obj["PartComponent"]?.ToString();
                if (string.IsNullOrEmpty(partComponent)) continue;

                // Parse the PartComponent string
                // Format: \\HOSTNAME\root\cimv2:Win32_UserAccount.Domain="DOMAIN",Name="Username"
                var admin = new LocalAdminInfo();
                
                if (partComponent.Contains("Win32_UserAccount"))
                {
                    admin.AccountType = "User";
                }
                else if (partComponent.Contains("Win32_Group"))
                {
                    admin.AccountType = "Group";
                }
                else
                {
                    admin.AccountType = "Unknown";
                }

                // Extract Domain and Name
                var domainMatch = System.Text.RegularExpressions.Regex.Match(partComponent, @"Domain=""([^""]+)""");
                var nameMatch = System.Text.RegularExpressions.Regex.Match(partComponent, @"Name=""([^""]+)""");

                if (domainMatch.Success)
                    admin.Domain = domainMatch.Groups[1].Value;
                if (nameMatch.Success)
                    admin.Name = nameMatch.Groups[1].Value;

                // Check if built-in
                admin.IsBuiltIn = admin.Name?.Equals("Administrator", StringComparison.OrdinalIgnoreCase) == true ||
                                  admin.Name?.Equals("Domain Admins", StringComparison.OrdinalIgnoreCase) == true;

                result.Members.Add(admin);
            }

            result.Count = result.Members.Count;
        }
        catch (Exception ex)
        {
            Log.Debug("Local admins via WMI failed, trying net localgroup: {Error}", ex.Message);
            result.Error = ex.Message;
            
            // Fallback: Try net localgroup command
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = "net",
                    Arguments = "localgroup Administrators",
                    UseShellExecute = false,
                    RedirectStandardOutput = true,
                    CreateNoWindow = true
                };

                var run = ProcessRunner.Run(psi);
                if (run != null)
                {
                    var output = run.Stdout;

                    // Parse output - members are listed after "Members" line and before "---" line
                    var lines = output.Split('\n');
                    bool inMembers = false;
                    
                    foreach (var line in lines)
                    {
                        var trimmed = line.Trim();
                        if (trimmed.StartsWith("---")) 
                        {
                            if (inMembers) break;
                            inMembers = true;
                            continue;
                        }
                        
                        if (inMembers && !string.IsNullOrEmpty(trimmed) && !trimmed.StartsWith("The command"))
                        {
                            result.Members.Add(new LocalAdminInfo
                            {
                                Name = trimmed,
                                AccountType = "Unknown"
                            });
                        }
                    }
                    result.Count = result.Members.Count;
                    result.Error = null; // Clear error if fallback worked
                }
            }
            catch (Exception fallbackEx)
            {
                Log.Warning("Local admins not readable (WMI: {Error}; net localgroup: {FallbackError})", ex.Message, fallbackEx.Message);
            }
        }

        return result;
    }
}
