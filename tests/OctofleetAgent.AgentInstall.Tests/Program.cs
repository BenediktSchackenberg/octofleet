using OctofleetAgent.Service;
using OctofleetAgent.Service.Inventory;

// How the agent was installed and what deploys it (AgentInstallation.Detect), with a fake machine: the shapes come
// from real Windows (AppMgmt values, the GPP cache of a domain workstation, EnterpriseDesktopAppManagement).
var failures = 0;
void Assert(bool ok, string what) { Console.WriteLine((ok ? "ok   " : "FAIL ") + what); if (!ok) failures++; }

const string Code = "{ACE97BAD-499A-4AEC-9057-CCAC812CE31E}";
const string Marker = @"SOFTWARE\Octofleet\Agent";
static Dictionary<string, object?> Vals(params (string, object?)[] v) => v.ToDictionary(x => x.Item1, x => x.Item2, StringComparer.OrdinalIgnoreCase);

// ---- 1. install script: no MSI, no marker
var script = AgentInstallation.Detect(new Fake());
Assert(script.Method == "script" && script.ProductCode == null && script.DeployedBy.Count == 0 && script.Errors.Count == 0, "script install: method script, nothing deploys it");

// ---- 2. MSI with its marker
var msi = AgentInstallation.Detect(new Fake { Products = { Code }, Versions = { [Code] = "0.9.4" }, Registry = { [Marker] = Vals(("InstallSource", "msi"), ("ProductCode", Code)) } });
Assert(msi.Method == "msi" && msi.ProductCode == Code && msi.MsiVersion == "0.9.4", "MSI: method, product code and version from Windows Installer");
Assert(msi.Evidence.Any(e => e.Contains(Code)) && !msi.Evidence.Any(e => e.Contains("missing")), "MSI: the evidence names the product");

// ---- 3. MSI whose marker was deleted: Windows Installer decides
var noMarker = AgentInstallation.Detect(new Fake { Products = { Code } });
Assert(noMarker.Method == "msi" && noMarker.Evidence.Any(e => e.Contains("marker") && e.Contains("missing")), "MSI without marker: still msi, the missing marker is named");

// ---- 4. stale marker: the package is gone (removed by hand), the marker says msi
var stale = AgentInstallation.Detect(new Fake { Registry = { [Marker] = Vals(("InstallSource", "msi"), ("ProductCode", Code)) } });
Assert(stale.Method == "unknown" && stale.ProductCode == Code, "stale marker: unknown, with the marker's product code");

// ---- 5. GPO Software Installation: by product code, by name; another package is not ours
const string AppMgmt = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Group Policy\AppMgmt";
var gpsi = AgentInstallation.Detect(new Fake
{
    Products = { Code },
    SubKeys = { [AppMgmt] = new[] { "{1}", "{2}", "{3}" } },
    Registry =
    {
        [AppMgmt + @"\{1}"] = Vals(("Deployment Name", "Agent package"), ("Product ID", Code.ToLowerInvariant()), ("GPO Name", "Agents - workstations")),
        [AppMgmt + @"\{2}"] = Vals(("Deployment Name", "7-Zip 24.08"), ("Product ID", "{23170F69-40C1-2702-2408-000001000000}"), ("GPO Name", "Software")),
        [AppMgmt + @"\{3}"] = Vals(("Deployment Name", "Octofleet Agent (old)"), ("Product ID", "{00000000-0000-0000-0000-000000000001}"), ("GPO ID", "{AAA}")),
    },
});
Assert(gpsi.DeployedBy.Count == 2 && gpsi.DeployedBy.All(d => d.Kind == "gpoSoftwareInstallation" && d.ComesBack == true), "Software Installation: ours by product code and by name, 7-Zip left out, both come back");
Assert(gpsi.DeployedBy[0].Gpo == "Agents - workstations" && gpsi.DeployedBy[1].Gpo == "{AAA}", "Software Installation: the GPO name, else its id");

// ---- 6. Group Policy Preferences: the real Winget-AutoUpdate items are not ours; an agent task applied once,
//         one reapplied, and a file copy
const string WauFiles = @"<Files clsid=""{215B2E53}""><File clsid=""{50BE44C8}"" name=""Install-WAU-Logon.ps1"" status=""Install-WAU-Logon.ps1"" removePolicy=""1""><Properties action=""U"" fromPath=""\\example\share\Install-WAU-Logon.ps1"" targetPath=""C:\Temp\Install-WAU-Logon.ps1""/></File></Files>";
const string WauTask = @"<ScheduledTasks clsid=""{CC63F200}""><TaskV2 clsid=""{D8896631}"" name=""Install-WAU-Logon"" image=""0""><Properties action=""C"" name=""Install-WAU-Logon""><Task version=""1.2""><Actions><Exec><Command>powershell.exe</Command><Arguments>-File C:\Temp\Install-WAU-Logon.ps1</Arguments></Exec></Actions></Task></Properties><Filters><FilterRunOnce hidden=""1"" not=""0"" bool=""AND"" id=""{1}""/></Filters></TaskV2></ScheduledTasks>";
const string AgentTasks = @"<ScheduledTasks clsid=""{CC63F200}""><ImmediateTaskV2 clsid=""{9756B581}"" name=""Install Octofleet &amp; agent""><Properties action=""C""><Task><Actions><Exec><Command>msiexec.exe</Command><Arguments>/i \\example\share\OctofleetAgent-v0.9.4.msi /qn</Arguments></Exec></Actions></Task></Properties><Filters><FilterRunOnce hidden=""1"" id=""{2}""/></Filters></ImmediateTaskV2><TaskV2 clsid=""{D8896631}"" name=""Agent every refresh""><Properties action=""R""><Task><Actions><Exec><Command>powershell.exe</Command><Arguments>-File \\example\share\Install-OctofleetAgent.ps1</Arguments></Exec></Actions></Task></Properties></TaskV2></ScheduledTasks>";
const string AgentFiles = @"<Files clsid=""{215B2E53}""><File clsid=""{50BE44C8}"" name=""OctofleetAgent.msi""><Properties action=""U"" fromPath=""\\example\share\OctofleetAgent-v0.9.4.msi"" targetPath=""C:\Temp\OctofleetAgent.msi""/></File></Files>";
var gpp = AgentInstallation.Detect(new Fake
{
    Products = { Code },
    Gpp = { ("{719BECA2}", "Files.xml", WauFiles), ("{719BECA2}", "ScheduledTasks.xml", WauTask), ("{AAA}", "ScheduledTasks.xml", AgentTasks), ("{AAA}", "Files.xml", AgentFiles) },
});
Assert(gpp.DeployedBy.Count == 3, $"GPP: only the agent's items (3), not Winget-AutoUpdate's - got {gpp.DeployedBy.Count}");
var once = gpp.DeployedBy.FirstOrDefault(d => d.Name == "Install Octofleet & agent");
Assert(once is { Kind: "gppScheduledTask", ApplyOnce: true, ComesBack: false, Gpo: "{AAA}" }, "GPP immediate task applied once: does not come back, name decoded, GPO GUID");
Assert(gpp.DeployedBy.Any(d => d is { Name: "Agent every refresh", Kind: "gppScheduledTask", ApplyOnce: false, ComesBack: true }), "GPP task without apply-once: comes back");
Assert(gpp.DeployedBy.Any(d => d is { Kind: "gppFile", ComesBack: false }), "GPP file copy: named, does not install by itself");

// ---- 7. startup script and Intune
const string Startup = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Group Policy\Scripts\Startup";
const string Mdm = @"SOFTWARE\Microsoft\EnterpriseDesktopAppManagement";
var other = AgentInstallation.Detect(new Fake
{
    Products = { Code },
    SubKeys = { [Startup] = new[] { "0" }, [Startup + @"\0"] = new[] { "0", "1" }, [Mdm] = new[] { "S-0-0-00" }, [Mdm + @"\S-0-0-00\MSI"] = new[] { Code.Trim('{', '}') } },
    Registry =
    {
        [Startup + @"\0"] = Vals(("DisplayName", "Startup - agents")),
        [Startup + @"\0\0"] = Vals(("Script", @"\\example\netlogon\Install-OctofleetAgent.ps1"), ("Parameters", "")),
        [Startup + @"\0\1"] = Vals(("Script", @"\\example\netlogon\map-drives.cmd")),
    },
});
Assert(other.DeployedBy.Any(d => d is { Kind: "startupScript", Name: "Install-OctofleetAgent.ps1", Gpo: "Startup - agents", ComesBack: null }), "startup script naming the agent: file name and GPO, comes back unknown");
Assert(!other.DeployedBy.Any(d => d.Name == "map-drives.cmd"), "another startup script is not ours");
Assert(other.DeployedBy.Any(d => d is { Kind: "intune", ComesBack: true }), "Intune: the MSI's product code under EnterpriseDesktopAppManagement");

// ---- 8. a part that throws costs that part only; the list is bounded
var broken = AgentInstallation.Detect(new Fake { ThrowOnMsi = true, Gpp = { ("{AAA}", "ScheduledTasks.xml", AgentTasks) } });
Assert(broken.Method == "script" && broken.Errors.Single().StartsWith("windowsInstaller") && broken.DeployedBy.Count == 2, "Windows Installer unreadable: named in the errors, the rest read");
var many = string.Concat(Enumerable.Range(0, 40).Select(i => $@"<TaskV2 clsid=""{{X}}"" name=""Octofleet {i}""><Properties/></TaskV2>"));
Assert(AgentInstallation.Detect(new Fake { Gpp = { ("{AAA}", "ScheduledTasks.xml", "<ScheduledTasks>" + many + "</ScheduledTasks>") } }).DeployedBy.Count == AgentInstallation.MaxDeployments, "deployments are capped");

// ---- MSI self-update (MsiSelfUpdate): who may update, how an upgrade ended, when it is tried again
{
    var t0 = new DateTime(2026, 12, 6, 12, 0, 0, DateTimeKind.Utc);
    AgentInstallationInfo Inst(string method, params AgentDeployment[] by) { var i = new AgentInstallationInfo { Method = method }; i.DeployedBy.AddRange(by); return i; }

    Assert(MsiSelfUpdate.Decide(Inst("msi")) == (true, null), "self-update: a plain MSI install updates itself");
    Assert(!MsiSelfUpdate.Decide(Inst("script")).Allowed && !MsiSelfUpdate.Decide(Inst("unknown")).Allowed, "self-update: only MSI installs use the MSI");
    var gpo = MsiSelfUpdate.Decide(Inst("msi", new AgentDeployment { Kind = "gpoSoftwareInstallation", Name = "Agent package", ComesBack = true }));
    Assert(!gpo.Allowed && gpo.Reason!.Contains("gpoSoftwareInstallation") && gpo.Reason.Contains("Agent package"), "self-update: off under GPO Software Installation, named");
    Assert(!MsiSelfUpdate.Decide(Inst("msi", new AgentDeployment { Kind = "intune", ComesBack = true })).Allowed, "self-update: off under Intune");
    Assert(!MsiSelfUpdate.Decide(Inst("msi", new AgentDeployment { Kind = "startupScript", ComesBack = null })).Allowed, "self-update: off under a startup script (may install again)");
    Assert(MsiSelfUpdate.Decide(Inst("msi", new AgentDeployment { Kind = "gppScheduledTask", ApplyOnce = true, ComesBack = false },
                                            new AgentDeployment { Kind = "gppFile", ComesBack = false })).Allowed, "self-update: on after a GPP item applied once or a copied file");

    string? NoLog(string _) => null;
    var started = new MsiUpdateState { Version = "0.9.101", StartedAt = t0, LogPath = @"C:\Windows\Logs\Octofleet\msi-update-0.9.101.log" };
    Assert(MsiSelfUpdate.Evaluate(null, "0.9.100", "0.9.100", t0, NoLog) == null, "evaluate: no state stays none");
    var done = MsiSelfUpdate.Evaluate(Copy(started), "0.9.101", "0.9.101", t0.AddMinutes(3), NoLog)!;
    Assert(done.Result == "succeeded" && done.FinishedAt == t0.AddMinutes(3), "evaluate: running the new version = succeeded");
    Assert(MsiSelfUpdate.Evaluate(Copy(started), "0.9.100", "0.9.100", t0.AddMinutes(10), NoLog)!.Result == "started", "evaluate: old version within 30 min = still started");
    const string Log1920 = "MSI (s) (A4:2C) [12:01:07:221]: Product: Octofleet Agent -- Error 1920. Service 'Octofleet Node Agent' (OctofleetNodeAgent) failed to start.\nMSI (s) (A4:2C) [12:01:09:001]: MainEngineThread is returning 1603\n";
    var failed = MsiSelfUpdate.Evaluate(Copy(started), "0.9.100", "0.9.100", t0.AddMinutes(31), _ => Log1920)!;
    Assert(failed.Result == "failed" && failed.Message!.StartsWith("Error 1920. Service"), "evaluate: old version after 30 min = failed, reason from the log");
    var noLog = MsiSelfUpdate.Evaluate(Copy(started), "0.9.100", "0.9.100", t0.AddMinutes(31), _ => throw new IOException("gone"))!;
    Assert(noLog.Result == "failed" && noLog.Message!.Contains("did not start"), "evaluate: unreadable log = failed with a plain reason");
    Assert(MsiSelfUpdate.Evaluate(new MsiUpdateState { Version = "0.9.101", Result = "failed", Message = "x" }, "0.9.101", "0.9.101", t0, NoLog)!.Message == "x", "evaluate: a failed state stays as it is");
    // the VM case: the new service ran while the rollback removed the product - not a success
    var orphan = MsiSelfUpdate.Evaluate(Copy(started), "0.9.101", null, t0.AddMinutes(3), NoLog)!;
    Assert(orphan.Result == "started", "evaluate: new version runs, no MSI registered, within 30 min = still started");
    const string Log1722 = "MSI (s) (F0:A8) [14:23:00:466]: Product: Octofleet Agent -- Error 1722. There is a problem with this Windows Installer package.\nMainEngineThread is returning 1603\n";
    var orphanLate = MsiSelfUpdate.Evaluate(Copy(started), "0.9.101", null, t0.AddMinutes(31), _ => Log1722)!;
    Assert(orphanLate.Result == "failed" && orphanLate.Message!.StartsWith("Error 1722."), "evaluate: ... after 30 min = failed with the log's reason");
    var orphanNoLog = MsiSelfUpdate.Evaluate(Copy(started), "0.9.101", "0.9.100", t0.AddMinutes(31), NoLog)!;
    Assert(orphanNoLog.Result == "failed" && orphanNoLog.Message!.Contains("Windows Installer has version 0.9.100"), "evaluate: running but registered older, no log = that reason");
    Assert(MsiSelfUpdate.Evaluate(Copy(started), "0.9.101", "0.9.101.0", t0.AddMinutes(3), NoLog)!.Result == "succeeded", "evaluate: a 4th version part does not matter");
    var wrong = new MsiUpdateState { Version = "0.9.102", StartedAt = t0, Result = "succeeded", FinishedAt = t0 };
    var fixedUp = MsiSelfUpdate.Evaluate(wrong, "0.9.101", "0.9.101", t0.AddHours(1), NoLog)!;
    Assert(fixedUp.Result == "failed" && fixedUp.Message!.Contains("older version runs"), "evaluate: a recorded success with an older version running is corrected to failed");
    var wrong2 = new MsiUpdateState { Version = "0.9.102", StartedAt = t0, Result = "succeeded", FinishedAt = t0 };
    Assert(MsiSelfUpdate.Evaluate(wrong2, "0.9.102", null, t0.AddHours(1), NoLog)!.Result == "failed", "evaluate: a recorded success without a registered MSI is corrected to failed");

    Assert(MsiSelfUpdate.ErrorFromLog("MSI (c) (10:14) [12:00:01:000]: MainEngineThread is returning 1618\n") == "msiexec ended with 1618: another installation was running", "log: 1618 named");
    Assert(MsiSelfUpdate.ErrorFromLog("Error 1316. The specified account already exists.\nMainEngineThread is returning 1603") == "Error 1316. The specified account already exists.", "log: plain error line");
    Assert(MsiSelfUpdate.ErrorFromLog("MainEngineThread is returning 0\nMainEngineThread is returning 3010") == null && MsiSelfUpdate.ErrorFromLog("") == null, "log: success codes and empty logs give no reason");

    Assert(MsiSelfUpdate.MayTry(null, "0.9.101", t0) && MsiSelfUpdate.MayTry(failed, "0.9.102", t0), "retry: no state or another version = try");
    Assert(!MsiSelfUpdate.MayTry(started, "0.9.101", t0.AddMinutes(5)) && MsiSelfUpdate.MayTry(started, "0.9.101", t0.AddMinutes(31)), "retry: a started upgrade is not started twice within 30 min");
    Assert(!MsiSelfUpdate.MayTry(failed, "0.9.101", t0.AddHours(6)) && MsiSelfUpdate.MayTry(failed, "0.9.101", t0.AddMinutes(31).AddHours(24)), "retry: a failed version waits 24 h");
    var busy = new MsiUpdateState { Version = "0.9.101", StartedAt = t0, Result = "failed", FinishedAt = t0, Message = "msiexec ended with 1618: another installation was running" };
    Assert(MsiSelfUpdate.MayTry(busy, "0.9.101", t0.AddHours(6)), "retry: 1618 (another installation) is tried at the next check");

    var report = MsiSelfUpdate.Report(Inst("msi"), failed)!;
    Assert(report.Mode == "msi" && report.Version == "0.9.101" && report.Result == "failed" && report.At == failed.FinishedAt && report.Message == failed.Message, "report: mode and the last upgrade");
    var off = MsiSelfUpdate.Report(Inst("msi", new AgentDeployment { Kind = "intune", ComesBack = true }), null)!;
    Assert(off.Mode == "off" && off.OffReason!.Contains("intune") && off.Version == null, "report: off with the reason");
    Assert(MsiSelfUpdate.Report(Inst("script"), null)!.Mode == "zip" && MsiSelfUpdate.Report(Inst("unknown"), null) == null, "report: script installs use the ZIP, unknown none");

    var dir = Path.Combine(Path.GetTempPath(), "msi-state-" + Guid.NewGuid().ToString("N"));
    var path = Path.Combine(dir, "update", "last-update.json");
    Assert(MsiSelfUpdate.ReadState(path) == null, "state file: missing = none");
    MsiSelfUpdate.WriteState(path, failed);
    var read = MsiSelfUpdate.ReadState(path)!;
    Assert(read.Version == "0.9.101" && read.Result == "failed" && read.Message == failed.Message && read.StartedAt == t0, "state file: written and read back");
    File.WriteAllText(path, "{not json");
    Assert(MsiSelfUpdate.ReadState(path) == null, "state file: broken = none");
    Directory.Delete(dir, true);

    static MsiUpdateState Copy(MsiUpdateState s) => new() { Version = s.Version, StartedAt = s.StartedAt, Result = s.Result, FinishedAt = s.FinishedAt, Message = s.Message, LogPath = s.LogPath };
}

Console.WriteLine(failures == 0 ? "All agent installation tests passed" : $"{failures} agent installation test(s) failed");
return failures == 0 ? 0 : 1;

class Fake : IAgentInstallSource
{
    public Dictionary<string, IReadOnlyDictionary<string, object?>> Registry { get; } = new(StringComparer.OrdinalIgnoreCase);
    public Dictionary<string, string[]> SubKeys { get; } = new(StringComparer.OrdinalIgnoreCase);
    public List<string> Products { get; } = new();
    public Dictionary<string, string> Versions { get; } = new(StringComparer.OrdinalIgnoreCase);
    public List<(string, string, string)> Gpp { get; } = new();
    public bool ThrowOnMsi { get; set; }
    public IReadOnlyDictionary<string, object?>? RegistryValues(string path) => Registry.TryGetValue(path, out var v) ? v : null;
    public IEnumerable<string> RegistrySubKeys(string path) => SubKeys.TryGetValue(path, out var v) ? v : Array.Empty<string>();
    public IEnumerable<string> MsiRelatedProducts(string upgradeCode) => ThrowOnMsi ? throw new InvalidOperationException("COM not registered") : Products;
    public string? MsiProductInfo(string productCode, string property) => property == "VersionString" && Versions.TryGetValue(productCode, out var v) ? v : null;
    public IEnumerable<(string Gpo, string File, string Text)> GppFiles() => Gpp;
}
