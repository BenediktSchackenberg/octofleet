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
