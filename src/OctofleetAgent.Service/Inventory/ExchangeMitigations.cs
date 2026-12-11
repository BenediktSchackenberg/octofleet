using System.Diagnostics;
using System.Text.Json;
using System.Xml.Linq;
using Microsoft.Win32;

namespace OctofleetAgent.Service.Inventory;

/// <summary>An IIS URL Rewrite rule as IIS applies it to a path (the effective configuration), all its fields.</summary>
public class RewriteRule
{
    public string Name { get; set; } = "";
    public bool Enabled { get; set; } = true;
    public string? MatchUrl { get; set; }
    public string? ServerVariable { get; set; }
    public string? ActionType { get; set; }
    public string? ActionValue { get; set; }
    public string? ActionUrl { get; set; }
    public string? StatusCode { get; set; }
    public string? PreCondition { get; set; }
    public List<RewriteCondition> Conditions { get; set; } = new();
}

public class RewriteCondition
{
    public string? Input { get; set; }
    public string? Pattern { get; set; }
    public bool Negate { get; set; }
}

public class RewritePreCondition
{
    public string Name { get; set; } = "";
    public List<RewriteCondition> Conditions { get; set; } = new();
}

/// <summary>The rewrite rules IIS applies to one path of the site ("/" = the site, "/owa", "/ecp", ...).</summary>
public class RewritePath
{
    public string Path { get; set; } = "/";
    public List<RewriteRule> Inbound { get; set; } = new();
    public List<RewriteRule> Outbound { get; set; } = new();
    public List<RewritePreCondition> PreConditions { get; set; } = new();
}

/// <summary>
/// Facts about an Exchange server that mitigation checks are evaluated against on the server (mitigations.py):
/// the build, the Emergency Mitigation (EM) service's applied and blocked mitigations, and the URL Rewrite rules of
/// every application of the Exchange site. The agent reports facts, not CVEs: which mitigation covers which CVE is
/// data on the server (Microsoft's EM table, checks an admin defines). Only on servers with Exchange installed.
/// </summary>
public class ExchangeFacts
{
    /// <summary>ExSetup.exe's file version ("15.2.2562.37"), the Exchange build</summary>
    public string? Build { get; set; }
    /// <summary>The EM service (MSExchangeMitigation): Running / Stopped / ..., null when missing</summary>
    public string? MitigationService { get; set; }
    /// <summary>Get-ExchangeServer's MitigationsEnabled / MitigationsApplied / MitigationsBlocked; null when not read</summary>
    public bool? MitigationsEnabled { get; set; }
    public List<string>? MitigationsApplied { get; set; }
    public List<string>? MitigationsBlocked { get; set; }
    /// <summary>When the EM state was read (it is read at most every 6 hours: loading Exchange's snap-in takes seconds)</summary>
    public DateTime? MitigationsReadAt { get; set; }
    public string? MitigationsError { get; set; }
    /// <summary>The site's rewrite rules per application path; null when IIS's configuration could not be read</summary>
    public List<RewritePath>? Rewrite { get; set; }
    public string? RewriteError { get; set; }
}

/// <summary>
/// Reads the Exchange facts: the build from ExSetup.exe, the EM state through Exchange's own cmdlet
/// (Get-ExchangeServer in a short PowerShell with Exchange's snap-in, the way Microsoft documents checking it), and
/// the URL Rewrite rules IIS applies to each application of Default Web Site - from the configuration files,
/// merged the way IIS does it (what Get-WebConfiguration returns, which Microsoft's EOMT checks): applicationHost.config,
/// its &lt;location path&gt; sections and the web.config files from the site down to the application; &lt;clear/&gt;
/// and &lt;remove name&gt; take inherited entries away.
/// </summary>
public static class ExchangeMitigations
{
    private static readonly Serilog.ILogger Log = Serilog.Log.ForContext(typeof(ExchangeMitigations));
    private const string SiteName = "Default Web Site";
    private static readonly TimeSpan EmReadInterval = TimeSpan.FromHours(6);
    private static (DateTime At, bool? Enabled, List<string>? Applied, List<string>? Blocked, string? Error)? _em;

    public static ExchangeFacts? Collect()
    {
        string? installPath;
        try
        {
            using var setup = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\ExchangeServer\v15\Setup");
            installPath = setup?.GetValue("MsiInstallPath") as string;
        }
        catch (Exception ex)
        {
            Log.Debug("Exchange setup key not readable: {Error}", ex.Message);
            return null;
        }
        if (string.IsNullOrWhiteSpace(installPath))
            return null;

        var facts = new ExchangeFacts();
        try
        {
            var exSetup = Path.Combine(installPath, "Bin", "ExSetup.exe");
            if (File.Exists(exSetup))
                facts.Build = FileVersionInfo.GetVersionInfo(exSetup).FileVersion;
        }
        catch (Exception ex) { Log.Debug("ExSetup.exe version not readable: {Error}", ex.Message); }
        facts.MitigationService = ServiceState("MSExchangeMitigation");
        if (facts.MitigationService != null)
        {
            var em = EmState();
            facts.MitigationsEnabled = em.Enabled;
            facts.MitigationsApplied = em.Applied;
            facts.MitigationsBlocked = em.Blocked;
            facts.MitigationsReadAt = em.At;
            facts.MitigationsError = em.Error;
        }
        try
        {
            var appHost = Path.Combine(Environment.SystemDirectory, "inetsrv", "config", "applicationHost.config");
            if (File.Exists(appHost))
                facts.Rewrite = SiteRules(XDocument.Load(appHost));
        }
        catch (Exception ex)
        {
            facts.RewriteError = ex.Message;
            Log.Warning("Exchange rewrite rules not read: {Error}", ex.Message);
        }
        return facts;
    }

    private static string? ServiceState(string name)
    {
        try
        {
            using var service = new System.ServiceProcess.ServiceController(name);
            return service.Status.ToString();
        }
        catch (InvalidOperationException) { return null; }   // not installed
        catch (Exception ex) { Log.Debug("Service {Name} not readable: {Error}", name, ex.Message); return null; }
    }

    private const string EmScript =
        "$ErrorActionPreference='Stop'; Add-PSSnapin Microsoft.Exchange.Management.PowerShell.SnapIn; " +
        "$s = Get-ExchangeServer -Identity $env:COMPUTERNAME; " +
        "[pscustomobject]@{ enabled = [bool]$s.MitigationsEnabled; applied = @($s.MitigationsApplied | ForEach-Object { \"$_\" }); " +
        "blocked = @($s.MitigationsBlocked | ForEach-Object { \"$_\" }) } | ConvertTo-Json -Compress";

    /// <summary>The EM state, read at most every 6 hours (kept in memory; a restarted agent reads it again).</summary>
    private static (DateTime At, bool? Enabled, List<string>? Applied, List<string>? Blocked, string? Error) EmState()
    {
        if (_em is { } cached && DateTime.UtcNow - cached.At < EmReadInterval)
            return cached;
        (DateTime, bool?, List<string>?, List<string>?, string?) result;
        try
        {
            var psi = new ProcessStartInfo
            {
                FileName = Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "powershell.exe"),
                Arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command \"" + EmScript.Replace("\"", "\\\"") + "\"",
                RedirectStandardInput = true,
            };
            var run = ProcessRunner.Run(psi, TimeSpan.FromSeconds(120));
            result = run == null ? (DateTime.UtcNow, null, null, null, "PowerShell did not start")
                : ParseEmState(run.Stdout) is { } parsed ? (DateTime.UtcNow, parsed.Enabled, parsed.Applied, parsed.Blocked, null)
                : (DateTime.UtcNow, null, null, null, FirstLine(run.Stderr) ?? "No answer from Get-ExchangeServer");
        }
        catch (Exception ex) { result = (DateTime.UtcNow, null, null, null, ex.Message); }
        if (result.Item5 != null)
            Log.Warning("Exchange mitigation state not read: {Error}", result.Item5);
        _em = result;
        return result;
    }

    private static string? FirstLine(string text) =>
        text.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).FirstOrDefault() is { } line
            ? line[..Math.Min(line.Length, 300)] : null;

    /// <summary>{"enabled":true,"applied":["PING1","M2.1.0"],"blocked":[]} -> the values; null when not that.</summary>
    internal static (bool Enabled, List<string> Applied, List<string> Blocked)? ParseEmState(string output)
    {
        int start = output.IndexOf('{'), end = output.LastIndexOf('}');
        if (start < 0 || end < start) return null;
        try
        {
            using var json = JsonDocument.Parse(output[start..(end + 1)]);
            var root = json.RootElement;
            List<string> List(string name) => root.TryGetProperty(name, out var v)
                ? (v.ValueKind == JsonValueKind.Array ? v.EnumerateArray().Select(e => e.ToString()) :
                   v.ValueKind == JsonValueKind.String ? new[] { v.GetString() ?? "" } : Array.Empty<string>())
                  .Where(s => s.Length > 0).ToList()
                : new List<string>();
            var enabled = root.TryGetProperty("enabled", out var e) && e.ValueKind == JsonValueKind.True;
            return (enabled, List("applied"), List("blocked"));
        }
        catch (JsonException) { return null; }
    }

    /// <summary>The effective rewrite rules of the site and each of its applications; null without the site.</summary>
    public static List<RewritePath>? SiteRules(XDocument appHost, Func<string, XDocument?>? loadWebConfig = null)
    {
        loadWebConfig ??= LoadWebConfig;
        var root = appHost.Root;
        var site = root?.Element("system.applicationHost")?.Element("sites")?.Elements("site")
            .FirstOrDefault(s => string.Equals((string?)s.Attribute("name"), SiteName, StringComparison.OrdinalIgnoreCase));
        if (root == null || site == null)
            return null;
        var result = new List<RewritePath>();
        var paths = site.Elements("application").Select(a => (string?)a.Attribute("path") ?? "/")
            .Distinct(StringComparer.OrdinalIgnoreCase).OrderBy(p => p.Length).ThenBy(p => p, StringComparer.OrdinalIgnoreCase);
        foreach (var path in paths)
        {
            var levels = Levels(root, site, path, loadWebConfig);
            var (inbound, outbound, pre) = Effective(levels);
            if (inbound.Count + outbound.Count + pre.Count > 0)
                result.Add(new RewritePath { Path = path, Inbound = inbound, Outbound = outbound, PreConditions = pre });
        }
        return result;
    }

    /// <summary>
    /// The &lt;system.webServer&gt; elements that apply to the site's application `path`, in IIS's order: the server,
    /// then for the site and each application above `path` (and `path` itself) its &lt;location&gt; and its web.config.
    /// </summary>
    public static List<XElement> Levels(XElement root, XElement site, string path, Func<string, XDocument?> loadWebConfig)
    {
        var levels = new List<XElement>();
        void Add(XElement? webServer) { if (webServer != null) levels.Add(webServer); }
        Add(root.Element("system.webServer"));
        var chain = new List<string> { "/" };
        if (path != "/")
            chain.AddRange(site.Elements("application").Select(a => (string?)a.Attribute("path") ?? "/")
                .Where(p => p != "/" && (path.Equals(p, StringComparison.OrdinalIgnoreCase)
                                         || path.StartsWith(p + "/", StringComparison.OrdinalIgnoreCase)))
                .OrderBy(p => p.Length));
        foreach (var app in chain)
        {
            Add(Location(root, app == "/" ? SiteName : SiteName + app));
            if (PhysicalPath(site, app) is { } physical)
                Add(loadWebConfig(Path.Combine(physical, "web.config"))?.Root?.Element("system.webServer"));
        }
        return levels;
    }

    private static XElement? Location(XElement root, string path) =>
        root.Elements("location").Where(l => string.Equals(((string?)l.Attribute("path") ?? "").Trim('/'), path,
            StringComparison.OrdinalIgnoreCase)).Select(l => l.Element("system.webServer")).LastOrDefault(w => w != null);

    /// <summary>The expanded physical path of the application's root virtual directory.</summary>
    private static string? PhysicalPath(XElement site, string app)
    {
        var application = site.Elements("application").FirstOrDefault(a =>
            string.Equals((string?)a.Attribute("path") ?? "/", app, StringComparison.OrdinalIgnoreCase));
        var directory = application?.Elements("virtualDirectory").FirstOrDefault(v => (string?)v.Attribute("path") == "/");
        var path = (string?)directory?.Attribute("physicalPath");
        return string.IsNullOrWhiteSpace(path) ? null : Environment.ExpandEnvironmentVariables(path);
    }

    private static XDocument? LoadWebConfig(string path)
    {
        if (!File.Exists(path))
            return null;
        try { return XDocument.Load(path); }
        catch (Exception ex) { Log.Debug("{Path} not readable: {Error}", path, ex.Message); return null; }
    }

    /// <summary>The inbound and outbound rules and the outbound preconditions after merging the levels.</summary>
    public static (List<RewriteRule> Inbound, List<RewriteRule> Outbound, List<RewritePreCondition> PreConditions) Effective(IEnumerable<XElement> levels)
    {
        var inbound = new List<RewriteRule>();
        var outbound = new List<RewriteRule>();
        var preConditions = new List<RewritePreCondition>();
        foreach (var webServer in levels)
        {
            var rewrite = webServer.Element("rewrite");
            if (rewrite == null)
                continue;
            if (rewrite.Element("rules") is { } rules)
                Merge(rules, "rule", inbound, r => r.Name, ReadRule);
            if (rewrite.Element("outboundRules") is { } outRules)
            {
                if (outRules.Element("preConditions") is { } pre)
                    Merge(pre, "preCondition", preConditions, p => p.Name, ReadPreCondition);
                Merge(outRules, "rule", outbound, r => r.Name, ReadRule);
            }
        }
        return (inbound, outbound, preConditions);
    }

    private static void Merge<T>(XElement collection, string itemName, List<T> items, Func<T, string> name, Func<XElement, T> read)
    {
        foreach (var element in collection.Elements())
        {
            var key = (string?)element.Attribute("name") ?? "";
            if (element.Name.LocalName == "clear")
                items.Clear();
            else if (element.Name.LocalName == "remove")
                items.RemoveAll(i => string.Equals(name(i), key, StringComparison.OrdinalIgnoreCase));
            else if (element.Name.LocalName == itemName)
            {
                items.RemoveAll(i => string.Equals(name(i), key, StringComparison.OrdinalIgnoreCase));
                items.Add(read(element));
            }
        }
    }

    private static RewriteRule ReadRule(XElement rule) => new()
    {
        Name = (string?)rule.Attribute("name") ?? "",
        Enabled = !string.Equals((string?)rule.Attribute("enabled"), "false", StringComparison.OrdinalIgnoreCase),
        MatchUrl = (string?)rule.Element("match")?.Attribute("url"),
        ServerVariable = (string?)rule.Element("match")?.Attribute("serverVariable"),
        ActionType = (string?)rule.Element("action")?.Attribute("type"),
        ActionValue = (string?)rule.Element("action")?.Attribute("value"),
        ActionUrl = (string?)rule.Element("action")?.Attribute("url"),
        StatusCode = (string?)rule.Element("action")?.Attribute("statusCode"),
        PreCondition = (string?)rule.Attribute("preCondition"),
        Conditions = Conditions(rule.Element("conditions")),
    };

    private static List<RewriteCondition> Conditions(XElement? conditions) =>
        conditions?.Elements("add").Select(c => new RewriteCondition
        {
            Input = (string?)c.Attribute("input"),
            Pattern = (string?)c.Attribute("pattern"),
            Negate = string.Equals((string?)c.Attribute("negate"), "true", StringComparison.OrdinalIgnoreCase),
        }).ToList() ?? new List<RewriteCondition>();

    private static RewritePreCondition ReadPreCondition(XElement pre) => new()
    {
        Name = (string?)pre.Attribute("name") ?? "",
        Conditions = Conditions(pre),
    };
}
