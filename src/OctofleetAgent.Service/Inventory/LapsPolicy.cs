namespace OctofleetAgent.Service.Inventory;

/// <summary>
/// The node's LAPS policy (local administrator password management): Windows LAPS, or legacy Microsoft
/// LAPS. Read from the registry only - the policy roots and the legacy client side extension's
/// registration; never a password, never the LAPS state key or Active Directory.
/// <para>Roots, value names and precedence: Microsoft Learn, "Configure policy settings for Windows LAPS"
/// (https://learn.microsoft.com/en-us/windows-server/identity/laps/laps-management-policy-settings) and
/// "Get started with Windows LAPS in legacy Microsoft LAPS emulation mode"
/// (https://learn.microsoft.com/en-us/windows-server/identity/laps/laps-scenarios-legacy), read 2026-11-30:
/// Windows LAPS reads the roots from the top down and uses the first one with at least one value;
/// settings are never shared across roots (a missing one takes its default); "If a Windows LAPS policy
/// is present, a legacy Microsoft LAPS policy is always ignored." The legacy value names
/// (AdmPwdEnabled, AdminAccountName, PasswordComplexity, PasswordLength, PasswordAgeDays,
/// PwdExpirationProtectionEnabled) are those of the legacy LAPS administrative template (AdmPwd.admx).</para>
/// </summary>
public class LapsInfo
{
    /// <summary>windowsLapsAd, windowsLapsEntra, windowsLapsOff (a Windows LAPS policy that backs up
    /// nowhere: BackupDirectory 0), legacy, notConfigured</summary>
    public string State { get; set; } = "notConfigured";
    /// <summary>Where the policy in effect comes from: csp (Intune/MDM), gpo (Group Policy), local (local
    /// configuration), legacy (legacy Microsoft LAPS Group Policy); null when none</summary>
    public string? PolicySource { get; set; }
    /// <summary>0 off, 1 Microsoft Entra ID, 2 Active Directory</summary>
    public int? BackupDirectory { get; set; }
    // The settings as set in the root in effect; null when not set there (Windows LAPS then uses its
    // default, which the server and the page show)
    public int? PasswordAgeDays { get; set; }
    public int? PasswordLength { get; set; }
    public int? PassphraseLength { get; set; }
    /// <summary>1-4 characters (4: large and small letters, numbers, specials), 5 the same with improved
    /// readability, 6-8 passphrases</summary>
    public int? PasswordComplexity { get; set; }
    /// <summary>The managed account; empty or null: the built-in administrator</summary>
    public string? AdministratorAccountName { get; set; }
    public bool? AdPasswordEncryptionEnabled { get; set; }
    public string? AdPasswordEncryptionPrincipal { get; set; }
    public int? AdEncryptedPasswordHistorySize { get; set; }
    /// <summary>Domain controllers: the DSRM password is backed up</summary>
    public bool? AdBackupDsrmPassword { get; set; }
    public bool? PasswordExpirationProtectionEnabled { get; set; }
    /// <summary>Hours after a use of the password until the post-authentication actions (0: none)</summary>
    public int? PostAuthenticationResetDelay { get; set; }
    /// <summary>1 reset the password, 3 also sign out, 5 also reboot, 11 sign out and end the account's processes</summary>
    public int? PostAuthenticationActions { get; set; }
    public bool? AutomaticAccountManagementEnabled { get; set; }
    /// <summary>A legacy Microsoft LAPS policy is set (AdmPwdEnabled = 1)</summary>
    public bool LegacyPolicy { get; set; }
    /// <summary>The legacy Microsoft LAPS client side extension is registered and its DLL is on disk</summary>
    public bool LegacyCseInstalled { get; set; }
    /// <summary>A Windows LAPS policy and a legacy one are both set: Windows LAPS ignores the legacy one</summary>
    public bool LegacyIgnored { get; set; }
    public string? Error { get; set; }

    // The managed account as Windows has it (LapsPolicy.AccountToCheck; null: not checked - no LAPS
    // manages a password, automatic account management, or older agents). Never its password.
    /// <summary>The account's name: the configured one, else the built-in administrator's (RID 500, its name is localised)</summary>
    public string? ManagedAccountName { get; set; }
    /// <summary>The account is the built-in administrator (no account name configured)</summary>
    public bool? ManagedAccountBuiltIn { get; set; }
    public bool? ManagedAccountExists { get; set; }
    /// <summary>false: the account is disabled - LAPS rotates a password nobody can use to sign in</summary>
    public bool? ManagedAccountEnabled { get; set; }
    /// <summary>The newest problem event of the LAPS log in the last 7 days (LapsPolicy.IssueEventIds); null: none or no log</summary>
    public int? LastIssueEventId { get; set; }
    public DateTime? LastIssueEventTime { get; set; }
}

/// <summary>Turns the values of the LAPS registry keys into <see cref="LapsInfo"/> (no Windows API, testable anywhere).</summary>
public static class LapsPolicy
{
    // Paths under HKEY_LOCAL_MACHINE, in the order Windows LAPS reads them
    public const string CspRoot = @"Software\Microsoft\Policies\LAPS";
    public const string GpoRoot = @"Software\Microsoft\Windows\CurrentVersion\Policies\LAPS";
    public const string LocalRoot = @"Software\Microsoft\Windows\CurrentVersion\LAPS\Config";
    public const string LegacyRoot = @"Software\Policies\Microsoft Services\AdmPwd";
    /// <summary>The legacy client side extension's registration; its DllName value names AdmPwd.dll</summary>
    public const string LegacyCseKey = @"Software\Microsoft\Windows NT\CurrentVersion\Winlogon\GPExtensions\{D76B9641-3288-4f75-942D-087DE603E3EA}";

    public static readonly (string Path, string Source)[] WindowsLapsRoots =
    {
        (CspRoot, "csp"), (GpoRoot, "gpo"), (LocalRoot, "local"),
    };

    /// <summary><paramref name="keys"/>: the values of each root by its path (null or missing: the key does
    /// not exist); <paramref name="legacyCseInstalled"/>: the legacy extension's DLL is registered and on disk.</summary>
    public static LapsInfo FromRegistry(IReadOnlyDictionary<string, IReadOnlyDictionary<string, object?>?> keys, bool legacyCseInstalled)
    {
        IReadOnlyDictionary<string, object?>? Values(string path) =>
            keys.TryGetValue(path, out var values) && values != null && values.Count > 0 ? values : null;

        var legacy = Values(LegacyRoot);
        var info = new LapsInfo
        {
            LegacyPolicy = Int(legacy, "AdmPwdEnabled") == 1,
            LegacyCseInstalled = legacyCseInstalled,
        };

        foreach (var (path, source) in WindowsLapsRoots)
        {
            var v = Values(path);
            if (v == null) continue;
            // the first root with a value is the policy; its missing settings take their defaults
            info.PolicySource = source;
            info.BackupDirectory = Int(v, "BackupDirectory");
            info.State = (info.BackupDirectory ?? 0) switch
            {
                1 => "windowsLapsEntra",
                2 => "windowsLapsAd",
                _ => "windowsLapsOff",
            };
            info.PasswordAgeDays = Int(v, "PasswordAgeDays");
            info.PasswordLength = Int(v, "PasswordLength");
            info.PassphraseLength = Int(v, "PassphraseLength");
            info.PasswordComplexity = Int(v, "PasswordComplexity");
            info.AdministratorAccountName = Text(v, "AdministratorAccountName");
            info.AdPasswordEncryptionEnabled = Flag(v, "ADPasswordEncryptionEnabled");
            info.AdPasswordEncryptionPrincipal = Text(v, "ADPasswordEncryptionPrincipal");
            info.AdEncryptedPasswordHistorySize = Int(v, "ADEncryptedPasswordHistorySize");
            info.AdBackupDsrmPassword = Flag(v, "ADBackupDSRMPassword");
            info.PasswordExpirationProtectionEnabled = Flag(v, "PasswordExpirationProtectionEnabled");
            info.PostAuthenticationResetDelay = Int(v, "PostAuthenticationResetDelay");
            info.PostAuthenticationActions = Int(v, "PostAuthenticationActions");
            info.AutomaticAccountManagementEnabled = Flag(v, "AutomaticAccountManagementEnabled");
            // "If a Windows LAPS policy is present, a legacy Microsoft LAPS policy is always ignored."
            info.LegacyIgnored = info.LegacyPolicy;
            return info;
        }

        if (info.LegacyPolicy)
        {
            info.State = "legacy";
            info.PolicySource = "legacy";
            info.PasswordAgeDays = Int(legacy, "PasswordAgeDays");
            info.PasswordLength = Int(legacy, "PasswordLength");
            info.PasswordComplexity = Int(legacy, "PasswordComplexity");
            info.AdministratorAccountName = Text(legacy, "AdminAccountName");
            info.PasswordExpirationProtectionEnabled = Flag(legacy, "PwdExpirationProtectionEnabled");
        }
        return info;
    }

    /// <summary>The Windows LAPS log (Event Viewer: Applications and Services Logs > Microsoft > Windows > LAPS > Operational)</summary>
    public const string EventLog = "Microsoft-Windows-LAPS/Operational";
    /// <summary>How far back the agent looks for a problem event</summary>
    public const int IssueEventDays = 7;

    /// <summary>
    /// The LAPS events that say something is wrong. From Microsoft Learn, "Windows LAPS troubleshooting
    /// guidance" and "Use Windows LAPS event logs" (read 2026-12-03): 10005 policy processing failed, 10006
    /// encryption needs domain functional level 2016, 10011 AD query failed, 10012 schema not extended, 10013
    /// the managed account was not found, 10017 AD password update failed, 10019 the local account's password
    /// update failed, 10025 / 10026 / 10032 / 10059 Entra discovery, authentication or failure code, 10027 no
    /// acceptable password, 10028 Entra password update failed, 10034 / 10035 encryption principal ambiguous or
    /// unknown, 10043 / 10048 / 10049 post-authentication reset or reboot failed, 10056 no writable domain
    /// controller, 10057 LDAP bind failed, 10065 insufficient rights. 10067 is not in Microsoft's lists; Windows
    /// logs it when the managed account is disabled (seen on Windows 11 nodes with the built-in administrator
    /// disabled).
    /// </summary>
    public static readonly int[] IssueEventIds =
    {
        10005, 10006, 10011, 10012, 10013, 10017, 10019, 10025, 10026, 10027, 10028, 10032, 10034, 10035,
        10043, 10048, 10049, 10056, 10057, 10059, 10065, 10067,
    };

    /// <summary>The event log query for the newest problem event: these IDs, the last <paramref name="days"/> days</summary>
    public static string IssueQuery(int days = IssueEventDays) =>
        $"*[System[({string.Join(" or ", IssueEventIds.Select(id => $"EventID={id}"))}) and TimeCreated[timediff(@SystemTime) <= {(long)days * 86_400_000}]]]";

    /// <summary>
    /// Which account to check for a policy: (the configured name, false), or (null, true) for the built-in
    /// administrator; null when there is nothing to check - no LAPS manages a password (not configured, or a
    /// Windows LAPS policy without a backup directory) or Windows LAPS manages the account itself (automatic
    /// account management creates and enables it).
    /// </summary>
    public static (string? Name, bool BuiltIn)? AccountToCheck(LapsInfo info)
    {
        if (info.State is not ("windowsLapsAd" or "windowsLapsEntra" or "legacy"))
            return null;
        if (info.State != "legacy" && info.AutomaticAccountManagementEnabled == true)
            return null;
        return info.AdministratorAccountName is { } name ? (name, false) : (null, true);
    }

    /// <summary>The newest problem event of the last <see cref="IssueEventDays"/> days, from events read newest first (bounded)</summary>
    public static (int Id, DateTime Time)? NewestIssue(IEnumerable<(int Id, DateTime TimeUtc)> events, DateTime nowUtc)
    {
        (int Id, DateTime Time)? newest = null;
        foreach (var (id, time) in events)
        {
            if (Array.IndexOf(IssueEventIds, id) < 0 || nowUtc - time > TimeSpan.FromDays(IssueEventDays))
                continue;
            if (newest == null || time > newest.Value.Time)
                newest = (id, time);
        }
        return newest;
    }

    /// <summary>A REG_DWORD (int), REG_QWORD (long) or a number in a string; null otherwise</summary>
    public static int? Int(IReadOnlyDictionary<string, object?>? values, string name)
    {
        if (values == null || !values.TryGetValue(name, out var value) || value == null) return null;
        return value switch
        {
            int i => i,
            long l when l >= int.MinValue && l <= int.MaxValue => (int)l,
            uint u when u <= int.MaxValue => (int)u,
            string s when int.TryParse(s.Trim(), out var parsed) => parsed,
            _ => null,
        };
    }

    public static bool? Flag(IReadOnlyDictionary<string, object?>? values, string name) =>
        Int(values, name) is int i ? i != 0 : null;

    public static string? Text(IReadOnlyDictionary<string, object?>? values, string name)
    {
        if (values == null || !values.TryGetValue(name, out var value) || value is not string s) return null;
        s = s.Trim();
        return s.Length == 0 ? null : s;
    }
}
