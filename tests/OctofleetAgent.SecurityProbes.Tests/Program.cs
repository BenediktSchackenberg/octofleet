using System.Text;
using OctofleetAgent.Service.Inventory;
using OctofleetAgent.Service.Security;
using Part = OctofleetAgent.Service.Inventory.SecurityProbes.Part;

// The security inventory inside the agent (NativeSecurityProbes): the WMI and firmware values turned into
// exactly what the PowerShell cmdlets gave before (SecurityValues), and the AppLocker policy's parsing.

var failures = 0;

Assert(SecurityValues.TpmManufacturer(1414548736) == "TPM"
    && SecurityValues.TpmManufacturer(0x49465800) == "IFX"
    && SecurityValues.TpmManufacturer(0x49424D20) == "IBM"
    && SecurityValues.TpmManufacturer(0x4D534654) == "MSFT", "TPM manufacturer bytes, padding and four-character IDs");
Assert(SecurityValues.TpmManufacturer(null) == "" && SecurityValues.TpmManufacturer(0) == "",
    "Unavailable manufacturer does not discard the TPM");

// --- dates: DMTF from WMI -> "/Date(ms)/" as PowerShell 5.1's ConvertTo-Json wrote them ---
// the value a node sent with 0.8.42 (Get-MpComputerStatus | ConvertTo-Json): "/Date(1796011068000)/" = 2026-11-30 03:57:48 UTC
Assert(SecurityValues.PsDate(SecurityValues.CimDate("20261130035748.000000+000")) == "/Date(1796011068000)/", "a UTC DMTF date as PowerShell wrote it");
Assert(SecurityValues.PsDate(SecurityValues.CimDate("20261130045748.000000+060")) == "/Date(1796011068000)/", "the same moment with +60 min offset");
Assert(SecurityValues.PsDate(SecurityValues.CimDate("20261129225748.000000-300")) == "/Date(1796011068000)/", "and with -300 min");
Assert(SecurityValues.PsDate(SecurityValues.CimDate("20261130041343.946000+000")) == "/Date(1796012023946)/", "milliseconds kept (microseconds cut)");
Assert(SecurityValues.PsDate(null) == "" && SecurityValues.PsDate(SecurityValues.CimDate(null)) == "", "no date: \"\" (a JSON null read as text, as lastFullScan before)");
Assert(SecurityValues.CimDate("2026113000102") == null && SecurityValues.CimDate("********000000.000000+000") == null
    && SecurityValues.CimDate("20261330001023.946000+000") == null && SecurityValues.CimDate("20261130001023.946000x000") == null,
    "short, wildcard, invalid month, no offset sign: no date");

// --- firewall: GpoBoolean ---
Assert(SecurityValues.GpoBoolean(1) == true && SecurityValues.GpoBoolean(0) == false && SecurityValues.GpoBoolean(2) == null && SecurityValues.GpoBoolean(null) == null,
    "GpoBoolean: 1 on, 0 off, NotConfigured and missing unknown (unknown is not off)");
bool? Fw(string json) => SecurityProbes.FirewallEnabled(System.Text.Json.JsonDocument.Parse(json).RootElement);
Assert(Fw("{\"Enabled\":1}") == true && Fw("{\"Enabled\":2}") == null && Fw("{\"Enabled\":\"False\"}") == false && Fw("{}") == null,
    "FirewallEnabled from JSON as before");

// --- BitLocker: the cmdlet's enum names ---
Assert(SecurityValues.VolumeStatus(0) == "FullyDecrypted" && SecurityValues.VolumeStatus(1) == "FullyEncrypted"
    && SecurityValues.VolumeStatus(4) == "EncryptionSuspended" && SecurityValues.VolumeStatus(9) == "Unknown" && SecurityValues.VolumeStatus(null) == null,
    "GetConversionStatus as VolumeStatus");
Assert(SecurityValues.ProtectionStatus(0) == "Off" && SecurityValues.ProtectionStatus(1) == "On" && SecurityValues.ProtectionStatus(2) == "Unknown",
    "ProtectionStatus");
Assert(SecurityValues.EncryptionMethod(0) == "None" && SecurityValues.EncryptionMethod(6) == "XtsAes128" && SecurityValues.EncryptionMethod(7) == "XtsAes256"
    && SecurityValues.EncryptionMethod(5) == "Hardware" && SecurityValues.EncryptionMethod(42) == "Unknown", "GetEncryptionMethod as EncryptionMethod");

// --- Secure Boot from the UEFI variable ---
Assert(SecurityValues.SecureBoot(0, 1) is { Supported: true, Enabled: true, Reason: null }, "SecureBoot = 1: on");
Assert(SecurityValues.SecureBoot(0, 0) is { Supported: true, Enabled: false }, "SecureBoot = 0: UEFI, off");
Assert(SecurityValues.SecureBoot(SecurityValues.ErrorInvalidFunction, null) is { Supported: false, Reason: "Not UEFI system" },
    "ERROR_INVALID_FUNCTION (a BIOS boot): not supported, as Confirm-SecureBootUEFI said");
Assert(SecurityValues.SecureBoot(SecurityValues.ErrorEnvvarNotFound, null) is { Supported: true, Enabled: false }, "no SecureBoot variable: UEFI, off");
Assert(SecurityValues.StoreGuid("PK") == SecurityValues.EfiGlobalVariable && SecurityValues.StoreGuid("KEK") == SecurityValues.EfiGlobalVariable
    && SecurityValues.StoreGuid("db") == SecurityValues.EfiImageSecurityDatabase && SecurityValues.StoreGuid("dbx") == SecurityValues.EfiImageSecurityDatabase,
    "PK/KEK under the global GUID, db/dbx under the image security database GUID");

// --- AppLocker: the effective policy XML, however large ---
var xml = new StringBuilder("<AppLockerPolicy Version=\"1\"><RuleCollection Type=\"Exe\" EnforcementMode=\"Enabled\">");
for (var i = 0; i < 20_000; i++)
    xml.Append($"<FilePathRule Id=\"{Guid.NewGuid()}\" Name=\"C:\\Program Files\\App {i}\\*' &amp; &lt;x&gt;\" Description=\"\" UserOrGroupSid=\"S-1-1-0\" Action=\"Allow\"><Conditions><FilePathCondition Path=\"%PROGRAMFILES%\\App {i}\\*\" /></Conditions></FilePathRule>");
xml.Append("</RuleCollection><RuleCollection Type=\"Msi\" EnforcementMode=\"AuditOnly\" /></AppLockerPolicy>\r\n");
var big = SecurityProbes.AppLocker(new Part(xml.ToString(), ""), "Running");
Assert(big.Available && big.AppIdSvcStatus == "Running" && big.Collections.Count == 2 && big.Collections[0].RuleCount == 20_000
    && big.Collections[1] is { Type: "Msi", EnforcementMode: "AuditOnly", RuleCount: 0 }, $"AppLocker policy of {xml.Length / 1024} KB read with all rules");
var none = SecurityProbes.AppLocker(new Part("", "\r\nGet-AppLockerPolicy : The term is not recognized\r\nAt line:1"), "Stopped");
Assert(!none.Available && none.Error == "Get-AppLockerPolicy : The term is not recognized", "no policy: the first line of the error");
var empty = SecurityProbes.AppLocker(new Part(SecurityValues.EmptyAppLockerPolicy, ""), "Stopped");
Assert(empty.Available && empty.Error == null && empty.Collections.Count == 0 && empty.AppIdSvcStatus == "Stopped",
    "no AppLocker policy key: the empty policy, as the cmdlet answered on both test nodes (<AppLockerPolicy Version=\"1\" />)");
var broken = SecurityProbes.AppLocker(new Part("<AppLockerPolicy>", ""), null);
Assert(!broken.Available && broken.Error != null, "broken XML: an error, no exception");

// --- Posture by value, not by localised command output (German Windows: netsh "EIN", account "Gast") ---
object? Reg(Dictionary<string, object?> values, string key, string value) => values.TryGetValue($@"{key}\{value}", out var v) ? v : null;
var localOn = new Dictionary<string, object?> { [$@"{PostureReads.FirewallLocalKey}\PublicProfile\EnableFirewall"] = 1 };
Assert(PostureReads.FirewallEnabled((k, v) => Reg(localOn, k, v)) == true, "firewall on in one local profile: on");
var policyOff = new Dictionary<string, object?>
{
    [$@"{PostureReads.FirewallLocalKey}\DomainProfile\EnableFirewall"] = 1,
    [$@"{PostureReads.FirewallLocalKey}\StandardProfile\EnableFirewall"] = 1,
    [$@"{PostureReads.FirewallLocalKey}\PublicProfile\EnableFirewall"] = 1,
    [$@"{PostureReads.FirewallPolicyKey}\DomainProfile\EnableFirewall"] = 0,
    [$@"{PostureReads.FirewallPolicyKey}\PrivateProfile\EnableFirewall"] = 0,
    [$@"{PostureReads.FirewallPolicyKey}\PublicProfile\EnableFirewall"] = 0,
};
Assert(PostureReads.FirewallEnabled((k, v) => Reg(policyOff, k, v)) == false, "Group Policy turns every profile off: off (policy wins over local)");
var allOff = new Dictionary<string, object?> { [$@"{PostureReads.FirewallLocalKey}\DomainProfile\EnableFirewall"] = 0, [$@"{PostureReads.FirewallLocalKey}\PublicProfile\EnableFirewall"] = "0" };
Assert(PostureReads.FirewallEnabled((k, v) => Reg(allOff, k, v)) == false, "every readable profile off: off");
Assert(PostureReads.FirewallEnabled((_, _) => null) == null, "nothing readable: unknown, not off");
Assert(PostureReads.FirewallEnabled((k, _) => k.Contains("Policies") ? throw new UnauthorizedAccessException() : 1) == true, "an unreadable policy key costs only itself");
Assert(PostureReads.FirewallEnabled((_, _) => "EIN") == null, "a text value (no number) is not taken as on");
Assert(PostureReads.GuestEnabled(new (string?, bool?)[] { ("S-1-5-21-1-2-3-500", false), ("S-1-5-21-1-2-3-501", true) }) == false, "the guest account (RID 501, named Gast) disabled");
Assert(PostureReads.GuestEnabled(new (string?, bool?)[] { ("S-1-5-21-1-2-3-501", false) }) == true, "the guest account enabled");
Assert(PostureReads.GuestEnabled(new (string?, bool?)[] { ("S-1-5-21-1-2-3-5010", false), ("S-1-5-32-501", false), (null, false) }) == false, "RID 5010 or a non-account SID is not the guest; none: false");
Assert(PostureReads.GuestEnabled(new (string?, bool?)[] { ("S-1-5-21-1-2-3-501", null) }) == null, "state unreadable: unknown");

if (failures > 0) { Console.Error.WriteLine($"{failures} security probe check(s) failed."); return 1; }
Console.WriteLine("All security probe checks passed.");
return 0;

void Assert(bool condition, string message)
{
    if (condition) { Console.WriteLine($"PASS  {message}"); return; }
    failures++;
    Console.Error.WriteLine($"FAILED: {message}");
}
