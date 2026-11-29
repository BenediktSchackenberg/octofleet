using System.Runtime.InteropServices;
using Microsoft.Win32;

namespace OctofleetAgent.Service.Security;

/// <summary>
/// Whether Windows audits process creation (Security event 4688) and writes the command line into it.
/// The effective advanced audit policy by AuditQuerySystemPolicy (needs SeSecurityPrivilege, which the
/// agent's SYSTEM account holds disabled: enabled for the call only), and the policy value
/// ProcessCreationIncludeCmdLine_Enabled. Never throws: null when it cannot be read.
/// </summary>
public static class AuditPolicy
{
    // Detailed Tracking > Audit Process Creation
    private static readonly Guid ProcessCreationSubcategory = new("0CCE922B-69AE-11D9-BED3-505054503030");
    private const uint PolicyAuditEventSuccess = 0x1;
    private const int ErrorPrivilegeNotHeld = 1314;
    private const int ErrorAccessDenied = 5;
    private static readonly object Gate = new();

    /// <summary>Set by the process monitor: where it takes process starts from ("audit4688",
    /// "processTrace", "wmi"); null while it is off</summary>
    public static volatile string? ProcessMonitorSource;

    [StructLayout(LayoutKind.Sequential)]
    private struct AuditPolicyInformation
    {
        public Guid AuditSubCategoryGuid;
        public uint AuditingInformation;
        public Guid AuditCategoryGuid;
    }

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool AuditQuerySystemPolicy([In] Guid[] subCategoryGuids, uint count, out IntPtr policy);

    [DllImport("advapi32.dll")]
    private static extern void AuditFree(IntPtr buffer);

    [StructLayout(LayoutKind.Sequential)]
    private struct Luid { public uint Low; public int High; }

    [StructLayout(LayoutKind.Sequential)]
    private struct TokenPrivileges { public int Count; public Luid Luid; public int Attributes; }

    [DllImport("kernel32.dll")]
    private static extern IntPtr GetCurrentProcess();

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr handle);

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);

    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool LookupPrivilegeValue(string? system, string name, out Luid luid);

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool AdjustTokenPrivileges(IntPtr token, bool disableAll, ref TokenPrivileges state, int length, IntPtr previous, IntPtr returnLength);

    /// <summary>true: successful process creations are audited (4688); false: not; null: unknown</summary>
    public static bool? ProcessCreationAudited()
    {
        if (!OperatingSystem.IsWindows()) return null;
        lock (Gate)
        {
            try
            {
                var (ok, value) = Query();
                if (ok) return value;
                var error = Marshal.GetLastWin32Error();
                if (error != ErrorPrivilegeNotHeld && error != ErrorAccessDenied) return null;
                if (!SetSecurityPrivilege(true)) return null;
                try
                {
                    (ok, value) = Query();
                    return ok ? value : null;
                }
                finally
                {
                    SetSecurityPrivilege(false);
                }
            }
            catch
            {
                return null;
            }
        }
    }

    /// <summary>true: 4688 carries the command line (policy "Include command line in process creation
    /// events"); false: not set; null: unknown</summary>
    public static bool? CommandLineIncluded()
    {
        if (!OperatingSystem.IsWindows()) return null;
        try
        {
            using var key = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System\Audit");
            return key?.GetValue("ProcessCreationIncludeCmdLine_Enabled") is int value && value == 1;
        }
        catch
        {
            return null;
        }
    }

    private static (bool Ok, bool Value) Query()
    {
        if (!AuditQuerySystemPolicy(new[] { ProcessCreationSubcategory }, 1, out var buffer) || buffer == IntPtr.Zero)
            return (false, false);
        try
        {
            var info = Marshal.PtrToStructure<AuditPolicyInformation>(buffer);
            return (true, (info.AuditingInformation & PolicyAuditEventSuccess) != 0);
        }
        finally
        {
            AuditFree(buffer);
        }
    }

    private static bool SetSecurityPrivilege(bool enable)
    {
        const uint TokenAdjustPrivileges = 0x20, TokenQuery = 0x8;
        if (!OpenProcessToken(GetCurrentProcess(), TokenAdjustPrivileges | TokenQuery, out var token)) return false;
        try
        {
            if (!LookupPrivilegeValue(null, "SeSecurityPrivilege", out var luid)) return false;
            var state = new TokenPrivileges { Count = 1, Luid = luid, Attributes = enable ? 0x2 : 0 };
            return AdjustTokenPrivileges(token, false, ref state, 0, IntPtr.Zero, IntPtr.Zero)
                && Marshal.GetLastWin32Error() == 0;
        }
        finally
        {
            CloseHandle(token);
        }
    }
}
