using System.Diagnostics.Eventing.Reader;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.Principal;

namespace OctofleetAgent.Service.Inventory;

/// <summary>
/// What Windows says about the LAPS-managed account and the LAPS log: whether the account exists and is
/// enabled, and the newest problem event. Two NetAPI calls for one account (no WMI, no enumeration of
/// all accounts) and one event log query that reads a single event. Never a password.
/// </summary>
[SupportedOSPlatform("windows")]
public static class LapsAccount
{
    /// <summary>Fills the managed account and the newest problem event into <paramref name="info"/>; each part fails on its own.</summary>
    public static void Read(LapsInfo info, Action<string, string> logProblem)
    {
        var account = LapsPolicy.AccountToCheck(info);
        if (account != null)
        {
            try
            {
                var name = account.Value.BuiltIn ? BuiltInAdministratorName() : account.Value.Name;
                info.ManagedAccountBuiltIn = account.Value.BuiltIn;
                info.ManagedAccountName = name;
                if (name != null)
                {
                    var (exists, enabled) = ReadAccount(name);
                    info.ManagedAccountExists = exists;
                    info.ManagedAccountEnabled = enabled;
                }
            }
            catch (Exception ex)
            {
                logProblem("account", ex.Message);
            }
        }

        try
        {
            var query = new EventLogQuery(LapsPolicy.EventLog, PathType.LogName, LapsPolicy.IssueQuery()) { ReverseDirection = true };
            using var reader = new EventLogReader(query);
            using var newest = reader.ReadEvent();   // newest first: one event is enough
            if (newest?.TimeCreated is DateTime time)
            {
                var issue = LapsPolicy.NewestIssue(new[] { (newest.Id, time.ToUniversalTime()) }, DateTime.UtcNow);
                info.LastIssueEventId = issue?.Id;
                info.LastIssueEventTime = issue?.Time;
            }
        }
        catch (EventLogNotFoundException)
        {
            // Windows without Windows LAPS (before April 2023 updates): no log, nothing to report
        }
        catch (Exception ex)
        {
            logProblem("events", ex.Message);
        }
    }

    /// <summary>The built-in administrator's name (RID 500 of the local account domain; renamed or localised, e.g. "Administrateur")</summary>
    private static string? BuiltInAdministratorName()
    {
        if (NetUserModalsGet(null, 2, out var buffer) != 0)
            return null;
        try
        {
            var modals = Marshal.PtrToStructure<USER_MODALS_INFO_2>(buffer);
            var domain = new SecurityIdentifier(modals.usrmod2_domain_id);
            var admin = new SecurityIdentifier($"{domain.Value}-500");
            var account = ((NTAccount)admin.Translate(typeof(NTAccount))).Value;
            var slash = account.IndexOf('\\');
            return slash >= 0 ? account[(slash + 1)..] : account;
        }
        finally
        {
            NetApiBufferFree(buffer);
        }
    }

    /// <summary>(exists, enabled) of a local account; (false, null) when there is none</summary>
    private static (bool Exists, bool? Enabled) ReadAccount(string name)
    {
        var rc = NetUserGetInfo(null, name, 1, out var buffer);
        if (rc == NERR_UserNotFound)
            return (false, null);
        if (rc != 0)
            throw new InvalidOperationException($"NetUserGetInfo failed ({rc})");
        try
        {
            var user = Marshal.PtrToStructure<USER_INFO_1>(buffer);
            return (true, (user.usri1_flags & UF_ACCOUNTDISABLE) == 0);
        }
        finally
        {
            NetApiBufferFree(buffer);
        }
    }

    private const int NERR_UserNotFound = 2221;
    private const uint UF_ACCOUNTDISABLE = 0x0002;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct USER_INFO_1
    {
        public string usri1_name;
        public IntPtr usri1_password;   // never read (NetUserGetInfo returns no password anyway)
        public uint usri1_password_age;
        public uint usri1_priv;
        public string usri1_home_dir;
        public string usri1_comment;
        public uint usri1_flags;
        public string usri1_script_path;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct USER_MODALS_INFO_2
    {
        public string usrmod2_domain_name;
        public IntPtr usrmod2_domain_id;
    }

    [DllImport("netapi32.dll", CharSet = CharSet.Unicode)]
    private static extern int NetUserGetInfo(string? servername, string username, int level, out IntPtr bufptr);

    [DllImport("netapi32.dll", CharSet = CharSet.Unicode)]
    private static extern int NetUserModalsGet(string? servername, int level, out IntPtr bufptr);

    [DllImport("netapi32.dll")]
    private static extern int NetApiBufferFree(IntPtr buffer);
}
