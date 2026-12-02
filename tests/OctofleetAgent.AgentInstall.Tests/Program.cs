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
