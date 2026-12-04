using OctofleetAgent.Service.Inventory;

// Which LAPS policy a node has (LapsPolicy.FromRegistry), from synthetic registry values: Windows LAPS from
// Intune (CSP), Group Policy or the local configuration, the first root with a value winning; legacy
// Microsoft LAPS; both; none.

var failures = 0;

static IReadOnlyDictionary<string, object?> Values(params (string Name, object? Value)[] values) =>
    values.ToDictionary(v => v.Name, v => v.Value, StringComparer.OrdinalIgnoreCase);

static Dictionary<string, IReadOnlyDictionary<string, object?>?> Keys() => new();

// none
var none = LapsPolicy.FromRegistry(Keys(), false);
Assert(none.State == "notConfigured" && none.PolicySource == null && !none.LegacyPolicy, "no keys: not configured");
var empty = Keys(); empty[LapsPolicy.GpoRoot] = Values();
Assert(LapsPolicy.FromRegistry(empty, false).State == "notConfigured", "an empty policy key is no policy");

// Windows LAPS by Group Policy, backed up to Active Directory
var gpo = Keys();
gpo[LapsPolicy.GpoRoot] = Values(("BackupDirectory", 2), ("PasswordAgeDays", 30), ("PasswordComplexity", 4), ("PasswordLength", 16),
    ("ADPasswordEncryptionEnabled", 1), ("ADBackupDSRMPassword", 0), ("PostAuthenticationActions", 3), ("PostAuthenticationResetDelay", 24),
    ("AdministratorAccountName", ""));
var ad = LapsPolicy.FromRegistry(gpo, false);
Assert(ad.State == "windowsLapsAd" && ad.PolicySource == "gpo" && ad.BackupDirectory == 2, "Group Policy, BackupDirectory 2: Windows LAPS (Active Directory)");
Assert(ad.PasswordAgeDays == 30 && ad.PasswordLength == 16 && ad.PasswordComplexity == 4, "password age, length, complexity");
Assert(ad.AdPasswordEncryptionEnabled == true && ad.AdBackupDsrmPassword == false, "AD encryption on, DSRM backup off");
Assert(ad.PostAuthenticationActions == 3 && ad.PostAuthenticationResetDelay == 24, "post-authentication actions and delay");
Assert(ad.AdministratorAccountName == null, "empty account name: the built-in administrator");
Assert(!ad.LegacyIgnored && !ad.LegacyPolicy, "no legacy policy");

// Intune (CSP) wins over Group Policy - settings are not merged across roots
var both = Keys();
both[LapsPolicy.CspRoot] = Values(("BackupDirectory", 1), ("PasswordAgeDays", 7));
both[LapsPolicy.GpoRoot] = Values(("BackupDirectory", 2), ("PasswordLength", 20));
var entra = LapsPolicy.FromRegistry(both, false);
Assert(entra.State == "windowsLapsEntra" && entra.PolicySource == "csp", "CSP before Group Policy: Microsoft Entra ID");
Assert(entra.PasswordAgeDays == 7 && entra.PasswordLength == null, "settings come from the root in effect only (length not taken from Group Policy)");

// a policy without BackupDirectory: Windows LAPS is off (default 0, the other settings are ignored)
var off = Keys(); off[LapsPolicy.GpoRoot] = Values(("PasswordAgeDays", 30));
var offInfo = LapsPolicy.FromRegistry(off, false);
Assert(offInfo.State == "windowsLapsOff" && offInfo.BackupDirectory == null, "a policy without BackupDirectory backs up nowhere");

// the local configuration (BackupDirectory 0 there stops the legacy emulation)
var local = Keys(); local[LapsPolicy.LocalRoot] = Values(("BackupDirectory", 0));
var localInfo = LapsPolicy.FromRegistry(local, false);
Assert(localInfo.State == "windowsLapsOff" && localInfo.PolicySource == "local", "local configuration, BackupDirectory 0");

// legacy Microsoft LAPS
var legacy = Keys();
legacy[LapsPolicy.LegacyRoot] = Values(("AdmPwdEnabled", 1), ("PasswordAgeDays", 30), ("PasswordLength", 14), ("PasswordComplexity", 4),
    ("AdminAccountName", "LocalAdm"), ("PwdExpirationProtectionEnabled", 1));
var legacyInfo = LapsPolicy.FromRegistry(legacy, true);
Assert(legacyInfo.State == "legacy" && legacyInfo.PolicySource == "legacy" && legacyInfo.LegacyCseInstalled, "AdmPwdEnabled 1: legacy LAPS, extension installed");
Assert(legacyInfo.AdministratorAccountName == "LocalAdm" && legacyInfo.PasswordLength == 14 && legacyInfo.PasswordExpirationProtectionEnabled == true, "legacy settings by their legacy names");
var legacyOff = Keys(); legacyOff[LapsPolicy.LegacyRoot] = Values(("AdmPwdEnabled", 0), ("PasswordLength", 14));
Assert(LapsPolicy.FromRegistry(legacyOff, true).State == "notConfigured", "AdmPwdEnabled 0: no legacy policy");

// both: Windows LAPS wins and ignores the legacy policy
var mixed = Keys();
mixed[LapsPolicy.GpoRoot] = Values(("BackupDirectory", 2));
mixed[LapsPolicy.LegacyRoot] = Values(("AdmPwdEnabled", 1), ("AdminAccountName", "LocalAdm"));
var mixedInfo = LapsPolicy.FromRegistry(mixed, true);
Assert(mixedInfo.State == "windowsLapsAd" && mixedInfo.LegacyPolicy && mixedInfo.LegacyIgnored, "both set: Windows LAPS, the legacy policy ignored");
Assert(mixedInfo.AdministratorAccountName == null, "the legacy account name is not taken over");

// value types as the registry returns them
Assert(LapsPolicy.Int(Values(("x", 5L)), "x") == 5 && LapsPolicy.Int(Values(("x", "12")), "x") == 12, "REG_QWORD and a number as text");
Assert(LapsPolicy.Int(Values(("x", new byte[] { 1 })), "x") == null && LapsPolicy.Int(Values(("x", "abc")), "x") == null, "binary or text: no number");
Assert(LapsPolicy.Flag(Values(("x", 0)), "x") == false && LapsPolicy.Flag(Values(), "x") == null, "flags: 0 is false, missing is unknown");

// the managed account to check: configured name, else the built-in administrator (RID 500); nothing when no
// LAPS manages a password or Windows LAPS manages the account itself
Assert(LapsPolicy.AccountToCheck(ad) == (null, true), "Windows LAPS (AD), no name: the built-in administrator");
var named = LapsPolicy.FromRegistry(new Dictionary<string, IReadOnlyDictionary<string, object?>?> { [LapsPolicy.CspRoot] = Values(("BackupDirectory", 1), ("AdministratorAccountName", " LapsAdmin ")) }, false);
Assert(LapsPolicy.AccountToCheck(named) == ("LapsAdmin", false), "Windows LAPS (Entra) with a name: that account");
var legacyNamed = LapsPolicy.FromRegistry(new Dictionary<string, IReadOnlyDictionary<string, object?>?> { [LapsPolicy.LegacyRoot] = Values(("AdmPwdEnabled", 1), ("AdminAccountName", "LocalAdm")) }, true);
Assert(LapsPolicy.AccountToCheck(legacyNamed) == ("LocalAdm", false), "legacy LAPS: its AdminAccountName");
Assert(LapsPolicy.AccountToCheck(none) == null, "not configured: nothing to check");
var backupOff = LapsPolicy.FromRegistry(new Dictionary<string, IReadOnlyDictionary<string, object?>?> { [LapsPolicy.GpoRoot] = Values(("BackupDirectory", 0)) }, false);
Assert(backupOff.State == "windowsLapsOff" && LapsPolicy.AccountToCheck(backupOff) == null, "Windows LAPS without a backup directory: nothing to check");
var automatic = LapsPolicy.FromRegistry(new Dictionary<string, IReadOnlyDictionary<string, object?>?> { [LapsPolicy.GpoRoot] = Values(("BackupDirectory", 2), ("AutomaticAccountManagementEnabled", 1)) }, false);
Assert(LapsPolicy.AccountToCheck(automatic) == null, "automatic account management: Windows LAPS creates and enables the account itself");
Assert(none.ManagedAccountEnabled == null && none.LastIssueEventId == null, "the registry alone sets no account state and no event");

// the newest problem event of the last 7 days
var now = new DateTime(2026, 12, 3, 22, 0, 0, DateTimeKind.Utc);
var events = new[] { (10004, now.AddHours(-1)), (10067, now.AddHours(-2)), (10013, now.AddDays(-3)), (10067, now.AddDays(-8)) };
Assert(LapsPolicy.NewestIssue(events, now) == (10067, now.AddHours(-2)), "10067 two hours ago: the newest problem (10004, a success, is not one)");
Assert(LapsPolicy.NewestIssue(new[] { (10067, now.AddDays(-8)) }, now) == null, "older than 7 days: none");
Assert(LapsPolicy.NewestIssue(new[] { (10004, now), (10018, now) }, now) == null, "only successes: none");
Assert(LapsPolicy.NewestIssue(new[] { (10017, now.AddDays(-1)), (10028, now.AddMinutes(-5)) }, now) == (10028, now.AddMinutes(-5)), "the newest wins, not the first");
Assert(LapsPolicy.NewestIssue(Array.Empty<(int, DateTime)>(), now) == null, "no events: none");
foreach (var id in new[] { 10005, 10013, 10017, 10019, 10027, 10028, 10043, 10067 })
    Assert(LapsPolicy.IssueEventIds.Contains(id), $"{id} is a problem event");
foreach (var id in new[] { 10003, 10004, 10018, 10020, 10021, 10022, 10029, 10041, 10044 })
    Assert(!LapsPolicy.IssueEventIds.Contains(id), $"{id} (start, success, configuration) is no problem");
var query = LapsPolicy.IssueQuery();
Assert(query.Contains("EventID=10067") && query.Contains("EventID=10005") && query.Contains("timediff(@SystemTime) <= 604800000"), "the query: the problem IDs, the last 7 days");
Assert(LapsPolicy.EventLog == "Microsoft-Windows-LAPS/Operational", "the LAPS operational log");

if (failures > 0) { Console.Error.WriteLine($"{failures} LAPS policy check(s) failed."); return 1; }
Console.WriteLine("All LAPS policy checks passed.");
return 0;

void Assert(bool condition, string message)
{
    if (condition) return;
    failures++;
    Console.Error.WriteLine($"FAILED: {message}");
}
