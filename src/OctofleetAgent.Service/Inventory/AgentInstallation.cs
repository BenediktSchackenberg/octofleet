using System.Text.RegularExpressions;

namespace OctofleetAgent.Service.Inventory;

/// <summary>How this agent was installed and what may install it again - for the console's node page, its
/// *Remove* warning and the uninstall (MSI packages are removed with msiexec, script installs by hand).</summary>
public class AgentInstallationInfo
{
    /// <summary>msi (Windows Installer has a product of the agent's UpgradeCode), script, or unknown
    /// (the MSI marker is there but Windows Installer knows no product - a stale marker)</summary>
    public string Method { get; set; } = "unknown";
    public string? ProductCode { get; set; }
    public string? MsiVersion { get; set; }
    /// <summary>Who deploys the agent (Group Policy, Intune) - empty when nothing points to a deployment</summary>
    public List<AgentDeployment> DeployedBy { get; set; } = new();
    /// <summary>What the answer is based on, in short sentences</summary>
    public List<string> Evidence { get; set; } = new();
    public List<string> Errors { get; set; } = new();
    /// <summary>How the agent updates itself and how its last MSI upgrade ended (null: not known)</summary>
    public AgentSelfUpdate? SelfUpdate { get; set; }
}

/// <summary>The agent's self-update, as the node page shows it (MsiSelfUpdate.Report)</summary>
public class AgentSelfUpdate
{
    /// <summary>msi (installs newer MSIs from the server), zip (script install: ZIP and update script), off</summary>
    public string Mode { get; set; } = "off";
    public string? OffReason { get; set; }
    /// <summary>The version of the last MSI upgrade the agent started, its result (started, succeeded, failed), when, and why it failed</summary>
    public string? Version { get; set; }
    public string? Result { get; set; }
    public DateTime? At { get; set; }
    public string? Message { get; set; }
}

public class AgentDeployment
{
    /// <summary>gpoSoftwareInstallation, gppScheduledTask, gppFile, startupScript, intune</summary>
    public string Kind { get; set; } = "";
    /// <summary>The deployment's or item's name (GPO software package, GPP item, script)</summary>
    public string? Name { get; set; }
    /// <summary>The GPO: its name where Windows keeps it, else its GUID</summary>
    public string? Gpo { get; set; }
    /// <summary>GPP: applied once ("Apply once and do not reapply")</summary>
    public bool? ApplyOnce { get; set; }
    /// <summary>Would install the agent again after it is removed (null: cannot tell)</summary>
    public bool? ComesBack { get; set; }
}

/// <summary>What the detection reads; the Windows implementation is WindowsAgentInstallSource, tests use a fake.</summary>
public interface IAgentInstallSource
{
    IReadOnlyDictionary<string, object?>? RegistryValues(string path);
    IEnumerable<string> RegistrySubKeys(string path);
    /// <summary>Product codes Windows Installer has for an UpgradeCode</summary>
    IEnumerable<string> MsiRelatedProducts(string upgradeCode);
    /// <summary>A product's property (VersionString, InstallSource), null when unknown</summary>
    string? MsiProductInfo(string productCode, string property);
    /// <summary>The cached Group Policy Preferences files: (GPO folder name, file name, text)</summary>
    IEnumerable<(string Gpo, string File, string Text)> GppFiles();
}

public static class AgentInstallation
{
    /// <summary>The agent MSI's UpgradeCode (installer/Package.wxs) - the same for every version</summary>
    public const string UpgradeCode = "{E8F9D4A2-7B3C-4E5F-9A1D-2C6B8F0E3D7A}";
    public const string MarkerKey = @"SOFTWARE\Octofleet\Agent";
    public const string AppMgmtKey = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Group Policy\AppMgmt";
    public const string StartupScriptsKey = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Group Policy\Scripts\Startup";
    public const string MdmAppsKey = @"SOFTWARE\Microsoft\EnterpriseDesktopAppManagement";
    public const int MaxDeployments = 20;
    public const int MaxText = 256;
    /// <summary>A GPP item or script belongs to the agent when it names it (Octofleet agent MSI, install script)</summary>
    private static readonly Regex AgentReference = new("octofleet", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    private static readonly Regex GppItem = new(@"<(\w+) clsid=""[^""]*"" name=""([^""]*)""[^>]*>", RegexOptions.CultureInvariant);

    public static AgentInstallationInfo Detect(IAgentInstallSource source)
    {
        var info = new AgentInstallationInfo();
        void Part(string name, Action read)
        {
            try { read(); }
            catch (Exception ex) { info.Errors.Add($"{name}: {Clip(ex.Message)}"); }
        }

        var products = new List<string>();
        Part("windowsInstaller", () => products.AddRange(source.MsiRelatedProducts(UpgradeCode).Where(p => !string.IsNullOrWhiteSpace(p)).Take(5)));
        IReadOnlyDictionary<string, object?>? marker = null;
        Part("marker", () => marker = source.RegistryValues(MarkerKey));
        var markerMsi = string.Equals(Text(marker, "InstallSource"), "msi", StringComparison.OrdinalIgnoreCase);

        if (products.Count > 0)
        {
            info.Method = "msi";
            info.ProductCode = products[0];
            Part("msiVersion", () => info.MsiVersion = Clip(source.MsiProductInfo(products[0], "VersionString")));
            info.Evidence.Add($"Windows Installer has the agent MSI {info.ProductCode}{(info.MsiVersion != null ? " " + info.MsiVersion : "")}");
            if (products.Count > 1) info.Evidence.Add($"Windows Installer has {products.Count} products of the agent's UpgradeCode");
            if (!markerMsi) info.Evidence.Add("the MSI marker (HKLM\\" + MarkerKey + ") is missing");
        }
        else if (markerMsi)
        {
            info.Method = "unknown";
            info.ProductCode = Clip(Text(marker, "ProductCode"));
            info.Evidence.Add("the MSI marker is there, but Windows Installer knows no product of the agent's UpgradeCode");
        }
        else
        {
            info.Method = "script";
            info.Evidence.Add("Windows Installer knows no agent MSI; no MSI marker");
        }

        Part("gpoSoftwareInstallation", () => SoftwareInstallation(source, info));
        Part("gpp", () => Preferences(source, info));
        Part("startupScripts", () => StartupScripts(source, info));
        if (info.ProductCode != null) Part("intune", () => Intune(source, info));
        return info;
    }

    /// <summary>GPO Software Installation: one AppMgmt subkey per assigned package, with its product code</summary>
    private static void SoftwareInstallation(IAgentInstallSource source, AgentInstallationInfo info)
    {
        foreach (var sub in source.RegistrySubKeys(AppMgmtKey).Take(200))
        {
            var v = source.RegistryValues(AppMgmtKey + "\\" + sub);
            var product = Text(v, "Product ID");
            var name = Text(v, "Deployment Name");
            var ours = (info.ProductCode != null && string.Equals(product, info.ProductCode, StringComparison.OrdinalIgnoreCase))
                       || (name != null && AgentReference.IsMatch(name));
            if (!ours) continue;
            Add(info, new AgentDeployment
            {
                Kind = "gpoSoftwareInstallation", Name = Clip(name), Gpo = Clip(Text(v, "GPO Name") ?? Text(v, "GPO ID")),
                // assigned packages are installed again while the computer is in the GPO's scope
                ComesBack = true,
            });
        }
    }

    /// <summary>Group Policy Preferences: a cached item (scheduled task, file) that names the agent</summary>
    private static void Preferences(IAgentInstallSource source, AgentInstallationInfo info)
    {
        foreach (var (gpo, file, text) in source.GppFiles().Take(200))
        {
            foreach (Match m in GppItem.Matches(text))
            {
                var tag = m.Groups[1].Value;
                var end = text.IndexOf("</" + tag + ">", m.Index, StringComparison.Ordinal);
                var body = end < 0 ? text.Substring(m.Index, Math.Min(text.Length - m.Index, 8000)) : text.Substring(m.Index, end - m.Index);
                if (!AgentReference.IsMatch(body)) continue;
                var once = body.Contains("FilterRunOnce", StringComparison.Ordinal);
                var task = tag.StartsWith("Task", StringComparison.Ordinal) || tag.StartsWith("ImmediateTask", StringComparison.Ordinal);
                Add(info, new AgentDeployment
                {
                    Kind = task ? "gppScheduledTask" : "gppFile",
                    Name = Clip(System.Net.WebUtility.HtmlDecode(m.Groups[2].Value)),
                    Gpo = Clip(gpo),
                    ApplyOnce = once,
                    // a task runs again at the next refresh unless applied once; a file only copies a file
                    ComesBack = task ? !once : false,
                });
            }
        }
    }

    /// <summary>Group Policy startup scripts that name the agent (they run at every start)</summary>
    private static void StartupScripts(IAgentInstallSource source, AgentInstallationInfo info)
    {
        foreach (var gpoKey in source.RegistrySubKeys(StartupScriptsKey).Take(50))
        {
            var gpoValues = source.RegistryValues(StartupScriptsKey + "\\" + gpoKey);
            var gpo = Text(gpoValues, "DisplayName") ?? Text(gpoValues, "GPOName");
            foreach (var scriptKey in source.RegistrySubKeys(StartupScriptsKey + "\\" + gpoKey).Take(50))
            {
                var v = source.RegistryValues(StartupScriptsKey + "\\" + gpoKey + "\\" + scriptKey);
                var script = Text(v, "Script");
                var parameters = Text(v, "Parameters");
                if (!AgentReference.IsMatch((script ?? "") + " " + (parameters ?? ""))) continue;
                Add(info, new AgentDeployment
                {
                    Kind = "startupScript", Name = Clip(script?.Split(new[] { '\\', '/' }).Last()), Gpo = Clip(gpo),
                    // a script that installs only when the agent is missing installs it again
                    ComesBack = null,
                });
            }
        }
    }

    /// <summary>Intune/MDM: the MSI's product code under EnterpriseDesktopAppManagement (per user SID or system)</summary>
    private static void Intune(IAgentInstallSource source, AgentInstallationInfo info)
    {
        var code = info.ProductCode!.Trim('{', '}');
        foreach (var sid in source.RegistrySubKeys(MdmAppsKey).Take(50))
        {
            foreach (var app in source.RegistrySubKeys(MdmAppsKey + "\\" + sid + "\\MSI").Take(200))
            {
                if (!string.Equals(app.Trim('{', '}'), code, StringComparison.OrdinalIgnoreCase)) continue;
                Add(info, new AgentDeployment { Kind = "intune", Name = "Line-of-business app (MSI)", ComesBack = true });
                return;
            }
        }
    }

    private static void Add(AgentInstallationInfo info, AgentDeployment d)
    {
        if (info.DeployedBy.Count < MaxDeployments) info.DeployedBy.Add(d);
    }

    private static string? Text(IReadOnlyDictionary<string, object?>? values, string name) =>
        values != null && values.TryGetValue(name, out var v) && v != null && v.ToString() is { Length: > 0 } s ? s : null;

    public static string? Clip(string? s) => s == null ? null : s.Length <= MaxText ? s : s.Substring(0, MaxText);
}
