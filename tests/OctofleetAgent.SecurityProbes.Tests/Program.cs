using System.Text;
using System.Text.Json;
using OctofleetAgent.Service.Inventory;
using Part = OctofleetAgent.Service.Inventory.SecurityProbes.Part;

// The security inventory's PowerShell parts in one process (SecurityProbes): the script's answer is split into
// the parts, and each part is read exactly as its own process's stdout and stderr were read before.

var failures = 0;

// An answer as the script writes it: { part: { out, err } }
static string Answer(params (string Name, string Out, string Err)[] parts) =>
    JsonSerializer.Serialize(parts.ToDictionary(p => p.Name, p => new Dictionary<string, string> { ["out"] = p.Out, ["err"] = p.Err }));

// --- the script ---
var script = SecurityProbes.Script;
Assert(!script.Contains('"') && !script.Contains('\n'), "the script is one line without double quotes (one -Command argument)");
foreach (var part in new[] { "defender", "firewall", "bitlocker", "bitlockerWmi", "tpm", "secureBoot", "secureBootStores", "appLocker" })
    Assert(script.Contains($"$p.{part} = Part {{"), $"the script has the part {part}, run through Part (its own try/catch)");
Assert(script.Contains("catch { [ordered]@{ out = ''; err = $_.ToString() } }"), "a part that throws gives its error, the others still run");
Assert(script.Contains("Get-MpComputerStatus | ConvertTo-Json") && script.Contains("Get-AppLockerPolicy -Effective -Xml")
    && script.Contains("Get-NetFirewallProfile -PolicyStore ActiveStore") && script.Contains("Confirm-SecureBootUEFI"),
    "each part runs the command its own process ran");
Assert(script.Contains("[Convert]::ToBase64String((Get-SecureBootUEFI -Name $s).Bytes)") && script.Contains("ConvertTo-Json -Compress } }"),
    "the Secure Boot stores: base64 of the bytes, one compressed JSON - the encoding as before");
Assert(script.EndsWith("$p | ConvertTo-Json -Compress -Depth 3"), "one JSON object with one key per part");

// --- each part as before ---
var defenderJson = """{"AntivirusEnabled":true,"RealTimeProtectionEnabled":false,"NISEnabled":true,"AntivirusSignatureVersion":"1.421.0.0","QuickScanEndTime":"\/Date(1764500000000)\/"}""";
var all = SecurityProbes.Parse(Answer(
    ("defender", defenderJson + "\r\n", ""),
    ("firewall", """[{"Name":"Domain","Enabled":"True"},{"Name":"Private","Enabled":"False"},{"Name":"Public","Enabled":"NotConfigured"}]""", ""),
    ("bitlocker", """{"MountPoint":"C:","VolumeStatus":"FullyEncrypted","ProtectionStatus":"On","EncryptionMethod":"XtsAes128"}""", ""),
    ("tpm", """{"TpmPresent":true,"TpmReady":true,"ManufacturerId":1414548736,"ManufacturerIdTxt":"MSFT","SpecVersion":"2.0, 0, 1.59"}""", ""),
    ("secureBoot", "True\r\n", ""),
    ("secureBootStores", """{"PK":"AAEC","KEK":null,"KEKError":"Variable is currently undefined: 0xC0000100","db":"AwQ=","dbx":"BQ=="}""", ""),
    ("appLocker", """<AppLockerPolicy Version="1"><RuleCollection Type="Exe" EnforcementMode="AuditOnly"><FilePathRule Id="1" /><FilePublisherRule Id="2" /></RuleCollection></AppLockerPolicy>""", "")),
    "", "Running");
Assert(all.Defender.Available && all.Defender.AntivirusEnabled == true && all.Defender.RealTimeProtectionEnabled == false
    && all.Defender.NicProtectionEnabled == true && all.Defender.SignatureVersion == "1.421.0.0" && all.Defender.LastQuickScan == "/Date(1764500000000)/",
    "Defender: Get-MpComputerStatus as before");
Assert(all.Firewall.Profiles.Select(p => (p.Name, p.Enabled)).SequenceEqual(new (string?, bool?)[] { ("Domain", true), ("Private", false), ("Public", null) }),
    "firewall: three profiles, NotConfigured unknown");
Assert(all.Bitlocker.Available && all.Bitlocker.Volumes.Count == 1 && all.Bitlocker.Volumes[0].ProtectionStatus == "On" && all.Bitlocker.Volumes[0].MountPoint == "C:",
    "BitLocker: one volume (a single object, not an array)");
Assert(all.Tpm.Present && all.Tpm.Ready && !all.Tpm.Owned && all.Tpm.ManufacturerId == "1414548736" && all.Tpm.SpecVersion == "2.0, 0, 1.59",
    "TPM: Get-Tpm with Win32_Tpm's spec version");
Assert(all.SecureBoot is { Supported: true, Enabled: true, Reason: null }, "Secure Boot on");
Assert(all.Stores != null && all.Stores["PK"]!.SequenceEqual(new byte[] { 0, 1, 2 }) && all.Stores["KEK"] == null
    && all.StoreErrors.SequenceEqual(new[] { "KEK: Variable is currently undefined: 0xC0000100" }), "Secure Boot stores and a store's error");
Assert(all.AppLocker.Available && all.AppLocker.AppIdSvcStatus == "Running" && all.AppLocker.Collections.Single() is { Type: "Exe", EnforcementMode: "AuditOnly", RuleCount: 2 },
    "AppLocker: the effective policy's collections");

// --- failing parts: each gives its error, the others still come ---
var broken = SecurityProbes.Parse(Answer(
    ("defender", "", "Get-MpComputerStatus : The term 'Get-MpComputerStatus' is not recognized as the name of a cmdlet"),
    ("firewall", """{"Name":"Domain","Enabled":1}""", ""),
    ("bitlocker", "", "The term 'Get-BitLockerVolume' is not recognized as the name of a cmdlet, function, script file, or operable program."),
    ("bitlockerWmi", "", "Invalid namespace"),
    ("tpm", "", "The term 'Get-Tpm' is not recognized as the name of a cmdlet"),
    ("secureBoot", "", "Cmdlet not supported on this platform: 0xC0000002"),
    ("appLocker", "", "\nGet-AppLockerPolicy : The term 'Get-AppLockerPolicy' is not recognized\nmore")),
    "", null);
Assert(broken.Defender is { Available: false, Error: null }, "Defender missing: not available (as an empty stdout before)");
Assert(broken.Firewall.Profiles.Single().Enabled == true, "the firewall still comes (GpoBoolean 1 = on)");
Assert(broken.Bitlocker is { Available: false, Reason: "BitLocker is not installed" }, "no BitLocker module and no WMI provider: not installed");
Assert(!broken.Tpm.Present && broken.Tpm.Error == null, "no Get-Tpm: no TPM");
Assert(broken.SecureBoot is { Supported: false, Reason: "Not UEFI system" } && broken.Stores == null, "BIOS boot: Secure Boot not supported, stores not read");
Assert(broken.AppLocker is { Available: false, Error: "Get-AppLockerPolicy : The term 'Get-AppLockerPolicy' is not recognized" }, "AppLocker: the first line of its error");

var wmi = SecurityProbes.Parse(Answer(("bitlocker", "", "is not recognized"),
    ("bitlockerWmi", """[{"MountPoint":"C:","ProtectionStatus":"On"},{"MountPoint":"D:","ProtectionStatus":"Off"}]""", "")), "", null);
Assert(wmi.Bitlocker.Available && wmi.Bitlocker.Volumes.Select(v => v.ProtectionStatus).SequenceEqual(new[] { "On", "Off" }), "BitLocker from WMI when the module is missing");

var badJson = SecurityProbes.Parse(Answer(("defender", "{not json", ""), ("tpm", "[", "")), "", null);
Assert(badJson.Defender.Error != null && badJson.Tpm.Error != null, "a part with broken output gives its error (as an exception in its process before)");

// --- the process as a whole ---
var notStarted = SecurityProbes.Failed(null, "Stopped");
Assert(notStarted.Defender.Error == "Failed to start PowerShell" && notStarted.Tpm.Error == "Failed to start PowerShell"
    && notStarted.AppLocker.Error == "Failed to start PowerShell" && notStarted.AppLocker.AppIdSvcStatus == "Stopped"
    && notStarted.Firewall.Profiles.Count == 0 && notStarted.Bitlocker.Volumes.Count == 0 && !notStarted.SecureBoot.Supported,
    "PowerShell not started: each part as its own process not starting before");
var timedOut = SecurityProbes.Failed("powershell.exe did not finish within 60 s", null);
Assert(timedOut.Defender.Error == "powershell.exe did not finish within 60 s" && timedOut.Tpm.Error == timedOut.Defender.Error, "the time limit: each part's error");
var silent = SecurityProbes.Parse("", "Execution of scripts is disabled on this system.", null);
Assert(silent.Defender is { Available: false } && silent.SecureBoot.Supported && !silent.SecureBoot.Enabled
    && silent.AppLocker.Error == "Execution of scripts is disabled on this system.", "no answer: every part as an empty stdout with that error");

// --- AppLocker XML size: the XML arrives identical, however large ---
var xml = new StringBuilder("<AppLockerPolicy Version=\"1\"><RuleCollection Type=\"Exe\" EnforcementMode=\"Enabled\">");
for (var i = 0; i < 20_000; i++)
    xml.Append($"<FilePathRule Id=\"{Guid.NewGuid()}\" Name=\"C:\\Program Files\\App {i}\\*' & <x>\" Description=\"\" UserOrGroupSid=\"S-1-1-0\" Action=\"Allow\"><Conditions><FilePathCondition Path=\"%PROGRAMFILES%\\App {i}\\*\" /></Conditions></FilePathRule>");
xml.Append("</RuleCollection></AppLockerPolicy>\r\n");
var bigXml = xml.ToString().Replace("' & <x>", "' &amp; &lt;x&gt;");
var split = SecurityProbes.Split(Answer(("appLocker", bigXml, "")));
Assert(split["appLocker"].Out == bigXml, $"AppLocker XML of {bigXml.Length / 1024} KB identical after the answer's JSON");
Assert(SecurityProbes.AppLocker(split["appLocker"], null).Collections.Single().RuleCount == 20_000, "and read with all 20,000 rules");
// Windows PowerShell 5.1 escapes <, >, ', & as \u003c, \u003e, \u0027, \u0026: the same text after parsing
var psEscaped = "{\"appLocker\":{\"out\":\"\\u003cAppLockerPolicy Version=\\\"1\\\"\\u003e\\u003cRuleCollection Type=\\\"Exe\\\" EnforcementMode=\\\"AuditOnly\\\"\\u003e\\u003cFilePathRule Id=\\\"1\\\" Name=\\\"it\\u0027s \\u0026amp; ok\\\" /\\u003e\\u003c/RuleCollection\\u003e\\u003c/AppLockerPolicy\\u003e\\r\\n\",\"err\":\"\"}}";
Assert(SecurityProbes.Split(psEscaped)["appLocker"].Out == "<AppLockerPolicy Version=\"1\"><RuleCollection Type=\"Exe\" EnforcementMode=\"AuditOnly\"><FilePathRule Id=\"1\" Name=\"it's &amp; ok\" /></RuleCollection></AppLockerPolicy>\r\n",
    "PowerShell's \\u escapes decode to the same XML");

// --- Secure Boot stores: the bytes identical through base64, the store JSON and the answer's JSON ---
var random = new Random(4688);
var pk = new byte[64 * 1024];
random.NextBytes(pk);
var allBytes = Enumerable.Range(0, 256).Select(b => (byte)b).ToArray();
var inner = "{\"PK\":\"" + Convert.ToBase64String(pk) + "\",\"KEK\":\"" + Convert.ToBase64String(allBytes) + "\",\"db\":null,\"dbError\":\"x\",\"dbx\":\"\"}";
var stores = SecurityProbes.Parse(Answer(("secureBoot", "False", ""), ("secureBootStores", inner, "")), "", null);
Assert(stores.Stores!["PK"]!.SequenceEqual(pk) && stores.Stores["KEK"]!.SequenceEqual(allBytes), "store bytes identical (64 KB random, every byte value)");
Assert(stores.Stores["db"] == null && stores.Stores["dbx"]!.Length == 0 && stores.StoreErrors.SequenceEqual(new[] { "db: x" }), "a missing store, an empty one, an error");
Assert(stores.SecureBoot is { Supported: true, Enabled: false }, "Secure Boot supported but off");

if (failures > 0) { Console.Error.WriteLine($"{failures} security probe check(s) failed."); return 1; }
Console.WriteLine("All security probe checks passed.");
return 0;

void Assert(bool condition, string message)
{
    if (condition) return;
    failures++;
    Console.Error.WriteLine($"FAILED: {message}");
}
