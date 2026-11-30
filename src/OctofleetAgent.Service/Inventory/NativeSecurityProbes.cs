using System.ComponentModel;
using System.Diagnostics;
using System.Management;
using System.Runtime.InteropServices;

namespace OctofleetAgent.Service.Inventory;

/// <summary>
/// The security inventory's Defender, firewall, BitLocker, TPM, Secure Boot and AppLocker parts inside the agent,
/// without starting PowerShell: the WMI classes the cmdlets wrap (Get-MpComputerStatus, Get-NetFirewallProfile
/// -PolicyStore ActiveStore, Get-BitLockerVolume, Get-Tpm), the UEFI variables Confirm-SecureBootUEFI and
/// Get-SecureBootUEFI read (GetFirmwareEnvironmentVariableEx),. AppLocker: no policy key, no process (the empty policy); with a policy, Get-AppLockerPolicy -Effective as
/// before. The results are the same objects with the same values as the PowerShell parts gave
/// (<see cref="SecurityValues"/>). Each part fails on its own, as before.
/// </summary>
public static class NativeSecurityProbes
{
    private static readonly Serilog.ILogger Log = Serilog.Log.ForContext(typeof(NativeSecurityProbes));
    private static readonly TimeSpan WmiTimeout = TimeSpan.FromSeconds(30);
    private static readonly string[] Stores = { "PK", "KEK", "db", "dbx" };

    public static SecurityProbes.Results Collect(string? appIdSvcStatus, Action<string, string> log)
    {
        var secureBoot = Guard("secureBoot", ReadSecureBoot, new SecurityProbes.SecureBootState(false, false, null), log);
        var storeErrors = new List<string>();
        var stores = secureBoot.Supported ? ReadStores(storeErrors) : null;
        return new SecurityProbes.Results(
            Guard("defender", ReadDefender, null, log) ?? new DefenderStatus { Available = false },
            Guard("firewall", ReadFirewall, new FirewallResult(), log),
            Guard("bitlocker", ReadBitlocker, new BitlockerResult(), log),
            Guard("tpm", ReadTpm, null, log) ?? new TpmInfo { Present = false },
            secureBoot, stores, storeErrors,
            ReadAppLocker(appIdSvcStatus, log));
    }

    private static T Guard<T>(string part, Func<T> read, T failed, Action<string, string> log)
    {
        try { return read(); }
        catch (Exception ex) { log(part, ex.Message); return failed; }
    }

    private static ManagementObjectCollection Query(string scope, string wql, ManagementNamedValueCollection? context = null)
    {
        var options = new ConnectionOptions { Timeout = WmiTimeout };
        if (context != null) options.Context = context;
        var ms = new ManagementScope(scope, options);
        ms.Connect();
        using var searcher = new ManagementObjectSearcher(ms, new ObjectQuery(wql),
            new System.Management.EnumerationOptions { Timeout = WmiTimeout, ReturnImmediately = false, Context = context });
        return searcher.Get();
    }

    /// <summary>A namespace or class that is not there (feature not installed) - not an error of the part</summary>
    private static bool Missing(ManagementException ex) =>
        ex.ErrorCode is ManagementStatus.InvalidNamespace or ManagementStatus.InvalidClass or ManagementStatus.NotFound;

    private static long? Number(ManagementBaseObject o, string name) => o[name] switch
    {
        null => null,
        IConvertible c => Convert.ToInt64(c),
        _ => null,
    };

    private static bool? Bool(ManagementBaseObject o, string name) => o[name] as bool?;

    private static DefenderStatus? ReadDefender()
    {
        try
        {
            using var rows = Query(@"\\.\root\Microsoft\Windows\Defender", "SELECT * FROM MSFT_MpComputerStatus");
            foreach (ManagementBaseObject o in rows)
                using (o)
                    return new DefenderStatus
                    {
                        Available = true,
                        AntivirusEnabled = Bool(o, "AntivirusEnabled"),
                        AntispywareEnabled = Bool(o, "AntispywareEnabled"),
                        RealTimeProtectionEnabled = Bool(o, "RealTimeProtectionEnabled"),
                        BehaviorMonitorEnabled = Bool(o, "BehaviorMonitorEnabled"),
                        IoavProtectionEnabled = Bool(o, "IoavProtectionEnabled"),
                        NicProtectionEnabled = Bool(o, "NISEnabled"),
                        SignatureLastUpdated = SecurityValues.PsDate(SecurityValues.CimDate(o["AntivirusSignatureLastUpdated"] as string)),
                        SignatureVersion = o["AntivirusSignatureVersion"]?.ToString(),
                        EngineVersion = o["AMEngineVersion"]?.ToString(),
                        ProductVersion = o["AMProductVersion"]?.ToString(),
                        LastQuickScan = SecurityValues.PsDate(SecurityValues.CimDate(o["QuickScanEndTime"] as string)),
                        LastFullScan = SecurityValues.PsDate(SecurityValues.CimDate(o["FullScanEndTime"] as string)),
                    };
            return null;   // no instance: Defender not there, as Get-MpComputerStatus failing before
        }
        catch (ManagementException ex) when (Missing(ex)) { return null; }
    }

    /// <summary>The effective profiles: the ActiveStore (local and Group Policy merged), as -PolicyStore ActiveStore</summary>
    private static FirewallResult ReadFirewall()
    {
        var result = new FirewallResult();
        var context = new ManagementNamedValueCollection { { "PolicyStore", "ActiveStore" } };
        using var rows = Query(@"\\.\root\StandardCimv2", "SELECT Name, Enabled FROM MSFT_NetFirewallProfile", context);
        foreach (ManagementBaseObject o in rows)
            using (o)
                result.Profiles.Add(new FirewallProfile { Name = o["Name"]?.ToString(), Enabled = SecurityValues.GpoBoolean(Number(o, "Enabled")) });
        return result;
    }

    private static BitlockerResult ReadBitlocker()
    {
        var result = new BitlockerResult();
        try
        {
            using var rows = Query(@"\\.\root\cimv2\Security\MicrosoftVolumeEncryption", "SELECT * FROM Win32_EncryptableVolume");
            foreach (ManagementObject o in rows)
                using (o)
                {
                    long? Method(string method, string outName)
                    {
                        try
                        {
                            using var outParams = o.InvokeMethod(method, null, null);
                            return outParams != null && Number(outParams, "ReturnValue") == 0 ? Number(outParams, outName) : null;
                        }
                        catch (ManagementException) { return null; }
                    }
                    result.Volumes.Add(new BitlockerVolume
                    {
                        // a drive letter as Get-BitLockerVolume shows it ("C:"), else the volume path
                        MountPoint = o["DriveLetter"]?.ToString() is { Length: > 0 } letter ? letter : o["DeviceID"]?.ToString(),
                        VolumeStatus = SecurityValues.VolumeStatus(Method("GetConversionStatus", "ConversionStatus")),
                        ProtectionStatus = SecurityValues.ProtectionStatus(Number(o, "ProtectionStatus")),
                        EncryptionMethod = SecurityValues.EncryptionMethod(Method("GetEncryptionMethod", "EncryptionMethod")),
                    });
                }
        }
        catch (ManagementException ex) when (Missing(ex))
        {
            result.Available = false;
            result.Reason = "BitLocker is not installed";
        }
        return result;
    }

    private static TpmInfo? ReadTpm()
    {
        try
        {
            using var rows = Query(@"\\.\root\cimv2\Security\MicrosoftTpm", "SELECT * FROM Win32_Tpm");
            foreach (ManagementObject o in rows)
                using (o)
                {
                    bool ready = false;
                    try
                    {
                        using var outParams = o.InvokeMethod("IsReady", null, null);
                        ready = outParams?["IsReady"] as bool? ?? false;
                    }
                    catch (ManagementException) { /* IsReady not offered: not ready, as Get-Tpm */ }
                    return TpmFrom(o, ready);
                }
            return null;   // no TPM
        }
        catch (ManagementException ex) when (Missing(ex)) { return null; }
    }

    // ManufacturerIdTxt was added in Windows 10 RS2. Decode the documented uint32
    // instead, so Server 2012/2016 and Windows 10 1607 retain their TPM inventory.
    internal static TpmInfo TpmFrom(ManagementBaseObject o, bool ready) => new()
    {
        Present = true,
        Ready = ready,
        Enabled = Bool(o, "IsEnabled_InitialValue") ?? false,
        Activated = Bool(o, "IsActivated_InitialValue") ?? false,
        Owned = Bool(o, "IsOwned_InitialValue") ?? false,
        ManufacturerId = o["ManufacturerId"]?.ToString(),
        ManufacturerIdTxt = SecurityValues.TpmManufacturer(Number(o, "ManufacturerId")),
        ManufacturerVersion = o["ManufacturerVersion"]?.ToString(),
        SpecVersion = o["SpecVersion"]?.ToString(),
    };

    // ---- UEFI variables (Secure Boot) ----

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern uint GetFirmwareEnvironmentVariableExW(string name, string guid, byte[] buffer, uint size, out uint attributes);

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);

    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool LookupPrivilegeValueW(string? system, string name, out long luid);

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    private struct TokenPrivileges { public uint Count; public long Luid; public uint Attributes; }

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool AdjustTokenPrivileges(IntPtr token, bool disableAll, ref TokenPrivileges state, uint length, IntPtr previous, IntPtr returnLength);

    [DllImport("kernel32.dll")]
    private static extern bool CloseHandle(IntPtr handle);

    private static int _privilege;   // 0 not tried, 1 enabled, -1 failed

    /// <summary>Reading UEFI variables needs SeSystemEnvironmentPrivilege enabled (LocalSystem has it, disabled)</summary>
    private static void EnablePrivilege()
    {
        if (_privilege != 0) return;
        const uint TokenAdjustPrivileges = 0x20, TokenQuery = 0x8, SePrivilegeEnabled = 0x2;
        if (!OpenProcessToken(Process.GetCurrentProcess().Handle, TokenAdjustPrivileges | TokenQuery, out var token)) { _privilege = -1; return; }
        try
        {
            if (!LookupPrivilegeValueW(null, "SeSystemEnvironmentPrivilege", out var luid)) { _privilege = -1; return; }
            var state = new TokenPrivileges { Count = 1, Luid = luid, Attributes = SePrivilegeEnabled };
            _privilege = AdjustTokenPrivileges(token, false, ref state, 0, IntPtr.Zero, IntPtr.Zero) && Marshal.GetLastWin32Error() == 0 ? 1 : -1;
        }
        finally { CloseHandle(token); }
    }

    /// <summary>(Win32 error, bytes) of one UEFI variable; the buffer grows up to 1 MB (dbx is tens of KB)</summary>
    private static (int Error, byte[]? Data) ReadVariable(string name, string guid)
    {
        EnablePrivilege();
        for (var size = 64 * 1024; size <= 1024 * 1024; size *= 4)
        {
            var buffer = new byte[size];
            var read = GetFirmwareEnvironmentVariableExW(name, guid, buffer, (uint)size, out _);
            if (read > 0) return (0, buffer[..(int)read]);
            var error = Marshal.GetLastWin32Error();
            if (error != SecurityValues.ErrorInsufficientBuffer) return (error, null);
        }
        return (SecurityValues.ErrorInsufficientBuffer, null);
    }

    private static SecurityProbes.SecureBootState ReadSecureBoot()
    {
        var (error, data) = ReadVariable("SecureBoot", SecurityValues.EfiGlobalVariable);
        return SecurityValues.SecureBoot(error, data is { Length: > 0 } ? data[0] : null);
    }

    /// <summary>PK, KEK, db, dbx byte for byte as Get-SecureBootUEFI returned them; a store not read is null and
    /// its error goes to <paramref name="errors"/></summary>
    private static Dictionary<string, byte[]?> ReadStores(List<string> errors)
    {
        var stores = new Dictionary<string, byte[]?>();
        foreach (var store in Stores)
        {
            try
            {
                var (error, data) = ReadVariable(store, SecurityValues.StoreGuid(store));
                stores[store] = data;
                if (data == null) errors.Add($"{store}: {new Win32Exception(error).Message}");
            }
            catch (Exception ex)
            {
                stores[store] = null;
                errors.Add($"{store}: {ex.Message}");
            }
        }
        return stores;
    }

    // ---- AppLocker ----

    /// <summary>The key AppLocker's applied policy (local and Group Policy) is written to; without it the
    /// effective policy is empty</summary>
    public const string AppLockerPolicyKey = @"SOFTWARE\Policies\Microsoft\Windows\SrpV2";

    /// <summary>No AppLocker policy (no SrpV2 key - most machines): the empty policy Get-AppLockerPolicy -Effective
    /// answers, without a process. A policy: the cmdlet as before, so its rules come from Windows itself (there is
    /// no COM class for it, and the cmdlet's .NET Framework assemblies do not load into the agent).</summary>
    private static AppLockerInfo ReadAppLocker(string? appIdSvcStatus, Action<string, string> log)
    {
        try
        {
            using var key = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(AppLockerPolicyKey);
            if (key == null) return SecurityProbes.AppLocker(new SecurityProbes.Part(SecurityValues.EmptyAppLockerPolicy, ""), appIdSvcStatus, log);
        }
        catch (Exception ex)
        {
            Log.Debug("AppLocker policy key not readable ({Error}); asking PowerShell", ex.Message);
        }
        return AppLockerByPowerShell(appIdSvcStatus, log);
    }

    private static AppLockerInfo AppLockerByPowerShell(string? appIdSvcStatus, Action<string, string> log)
    {
        try
        {
            var run = ProcessRunner.Run(new ProcessStartInfo
            {
                FileName = "powershell.exe",
                Arguments = "-NoProfile -NonInteractive -Command \"$ProgressPreference = 'SilentlyContinue'; Get-AppLockerPolicy -Effective -Xml\"",
            });
            if (run == null) return new AppLockerInfo { AppIdSvcStatus = appIdSvcStatus, Error = SecurityProbes.StartFailed };
            return SecurityProbes.AppLocker(new SecurityProbes.Part(run.Stdout, run.Stderr), appIdSvcStatus, log);
        }
        catch (Exception ex)
        {
            log("appLocker", ex.Message);
            return new AppLockerInfo { AppIdSvcStatus = appIdSvcStatus, Error = ex.Message };
        }
    }
}
