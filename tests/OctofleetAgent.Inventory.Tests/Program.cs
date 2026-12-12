using System.Data.SQLite;
using System.Reflection;
using System.Management;
using OctofleetAgent.Service.Inventory;

// Self-contained regression runner; all inputs are synthetic, temporary files.
var testRoot = Path.Combine(Path.GetTempPath(), $"octofleet-inventory-tests-{Guid.NewGuid():N}");
Directory.CreateDirectory(testRoot);
try
{
    // An in-memory WMI schema matching pre-RS2 Win32_Tpm: no access to the machine's TPM.
    using (var oldTpm = new ManagementClass())
    {
        oldTpm.Properties.Add("IsEnabled_InitialValue", true);
        oldTpm.Properties.Add("IsActivated_InitialValue", true);
        oldTpm.Properties.Add("IsOwned_InitialValue", true);
        oldTpm.Properties.Add("ManufacturerId", (uint)0x49465800);
        oldTpm.Properties.Add("ManufacturerVersion", "5.63");
        oldTpm.Properties.Add("SpecVersion", "1.2, 2, 0");
        var tpm = NativeSecurityProbes.TpmFrom(oldTpm, true);
        Assert(tpm.Present && tpm.Ready && tpm.Enabled && tpm.Owned && tpm.ManufacturerIdTxt == "IFX",
            "TPM remains present without the optional ManufacturerIdTxt property");
        oldTpm.Properties.Add("ManufacturerIdTxt", "IFX");
        Assert(NativeSecurityProbes.TpmFrom(oldTpm, true).ManufacturerIdTxt == "IFX",
            "New TPM schemas retain the same manufacturer text");
    }
    // Patch levels: the highest file version of the component's major (and minor/build) version
    Assert(ComponentVersions.HighestVersion(new[] { "4.8.9032.0 built by: NET481REL1", "4.8.9366.0 built by: NET481REL1LAST_C",
        "4.8.9300.0", null, "", "14.8.9400.0", "garbage" }, 4) == "4.8.9366.0",
        ".NET 4.x: the highest 4.x file version, without the build text");
    Assert(ComponentVersions.HighestVersion(new[] { "2.0.50727.9192 (WinRelRS6.050727-9100)", "2.0.50727.8990", "6.1.7600.16385" },
        2, 0, 50727) == "2.0.50727.9192", ".NET 3.5: CLR 2.0 file versions only");
    Assert(ComponentVersions.HighestVersion(new[] { "16.0.20326.20440", "16.0.20326.20278", "16.0.17928.20238" }, 16, 0)
        == "16.0.20326.20440", "SharePoint: the newest patched Microsoft.SharePoint file");
    Assert(ComponentVersions.HighestVersion(new[] { "4.8" }, 4) == "4.8.0.0", "Short versions are written with four parts");
    Assert(ComponentVersions.HighestVersion(Array.Empty<string?>(), 4) == null, "No files: no version");

    // Exchange: the rewrite rules IIS applies to each application of Default Web Site, merged from
    // applicationHost.config, its <location> sections and the web.config files from the site down (IIS's order)
    {
        const string csp = "<rule name=\"EEMS M2.1 OWA CSP - outbound\" preCondition=\"EEMS M2.1 OWA SPA HTML shell - precondition\">" +
            "<match serverVariable=\"RESPONSE_Content_Security_Policy\" pattern=\"(.*)\" />" +
            "<action type=\"Rewrite\" value=\"{R:1}; script-src-attr 'none'\" /></rule>";
        const string pre = "<preConditions><preCondition name=\"EEMS M2.1 OWA SPA HTML shell - precondition\">" +
            "<add input=\"{RESPONSE_CONTENT_TYPE}\" pattern=\"^text/html\" />" +
            "<add input=\"{REQUEST_URI}\" pattern=\"^/owa/?($|\\?|default\\.aspx)\" /></preCondition></preConditions>";
        const string inbound = "<rules><rule name=\"X-BEResource Abort - inbound\" stopProcessing=\"true\"><match url=\".*\" />" +
            "<conditions><add input=\"{HTTP_COOKIE}\" pattern=\"X-BEResource=.+/.+~.+\" /><add input=\"{HTTPS}\" pattern=\"off\" negate=\"true\" /></conditions>" +
            "<action type=\"AbortRequest\" /></rule></rules>";
        var appHost = System.Xml.Linq.XDocument.Parse(
            "<configuration><system.applicationHost><sites><site name=\"Default Web Site\">" +
            "<application path=\"/\"><virtualDirectory path=\"/\" physicalPath=\"C:\\site\" /></application>" +
            "<application path=\"/owa\"><virtualDirectory path=\"/\" physicalPath=\"C:\\owa\" /></application>" +
            "<application path=\"/owa/Calendar\"><virtualDirectory path=\"/\" physicalPath=\"C:\\cal\" /></application>" +
            "<application path=\"/ecp\"><virtualDirectory path=\"/\" physicalPath=\"C:\\ecp\" /></application>" +
            "</site></sites></system.applicationHost>" +
            "<system.webServer><rewrite><outboundRules><rule name=\"Server wide\"><action type=\"Rewrite\" value=\"x\" /></rule></outboundRules></rewrite></system.webServer>" +
            $"<location path=\"Default Web Site\"><system.webServer><rewrite>{inbound}</rewrite></system.webServer></location>" +
            "<location path=\"Default Web Site/owa\"><system.webServer><rewrite><outboundRules><remove name=\"Server wide\" /></outboundRules></rewrite></system.webServer></location>" +
            "</configuration>");
        var files = new Dictionary<string, System.Xml.Linq.XDocument>(StringComparer.OrdinalIgnoreCase)
        {
            [Path.Combine("C:\\site", "web.config")] = System.Xml.Linq.XDocument.Parse(
                "<configuration><system.webServer><rewrite><outboundRules><rule name=\"Site rule\" enabled=\"false\"><action type=\"Rewrite\" value=\"y\" /></rule></outboundRules></rewrite></system.webServer></configuration>"),
            [Path.Combine("C:\\owa", "web.config")] = System.Xml.Linq.XDocument.Parse(
                $"<configuration><system.webServer><rewrite><outboundRules>{pre}{csp}</outboundRules></rewrite></system.webServer></configuration>"),
            [Path.Combine("C:\\ecp", "web.config")] = System.Xml.Linq.XDocument.Parse(
                "<configuration><system.webServer><rewrite><rules><clear /></rules><outboundRules><clear /></outboundRules></rewrite></system.webServer></configuration>"),
        };
        var paths = ExchangeMitigations.SiteRules(appHost, path => files.GetValueOrDefault(path));
        Assert(paths != null, "Exchange site: rules read");
        var byPath = paths!.ToDictionary(p => p.Path);
        Assert(byPath["/"].Inbound.Count == 1 && byPath["/"].Inbound[0].Conditions.Count == 2 && byPath["/"].Inbound[0].Conditions[1].Negate
            && byPath["/"].Inbound[0].ActionType == "AbortRequest" && byPath["/"].Inbound[0].MatchUrl == ".*",
            "Site: the inbound rule with its match, conditions (negate) and action");
        var owa = byPath["/owa"];
        Assert(owa.Outbound.Select(r => r.Name).SequenceEqual(new[] { "Site rule", "EEMS M2.1 OWA CSP - outbound" }),
            "OWA: the site's rule is inherited, the server's is removed by <remove name>, OWA's own is added");
        var rule = owa.Outbound[1];
        Assert(rule.Enabled && rule.ServerVariable == "RESPONSE_Content_Security_Policy" && rule.ActionType == "Rewrite"
            && rule.ActionValue == "{R:1}; script-src-attr 'none'" && rule.PreCondition == "EEMS M2.1 OWA SPA HTML shell - precondition",
            "OWA: the CSP rule with its match, action and precondition");
        Assert(!owa.Outbound[0].Enabled, "OWA: a disabled rule is reported as disabled");
        Assert(owa.PreConditions.Count == 1 && owa.PreConditions[0].Conditions.Count == 2
            && owa.PreConditions[0].Conditions[0].Input == "{RESPONSE_CONTENT_TYPE}", "OWA: the precondition with its conditions");
        Assert(owa.Inbound.Count == 1, "OWA: inherits the site's inbound rule");
        Assert(byPath["/owa/Calendar"].Outbound.Count == 2, "A nested application inherits OWA's rules");
        Assert(!byPath.ContainsKey("/ecp"), "ECP: <clear /> removes inherited inbound and outbound rules (no rules: not listed)");
        var noSite = System.Xml.Linq.XDocument.Parse("<configuration><system.applicationHost><sites /></system.applicationHost></configuration>");
        Assert(ExchangeMitigations.SiteRules(noSite, _ => null) == null, "No Default Web Site: nothing read");
        // the EM state from Get-ExchangeServer (ConvertTo-Json): a single value comes as a string
        var em = ExchangeMitigations.ParseEmState("WARNING: x\n{\"enabled\":true,\"applied\":[\"PING1\",\"M2.1.0\"],\"blocked\":\"M1\"}");
        Assert(em is { Enabled: true } && em.Value.Applied.SequenceEqual(new[] { "PING1", "M2.1.0" }) && em.Value.Blocked.SequenceEqual(new[] { "M1" }),
            "EM state: applied and blocked mitigations");
        Assert(ExchangeMitigations.ParseEmState("Add-PSSnapin : not found") == null, "EM state: no JSON, no state");
    }

    var database = Path.Combine(testRoot, "Cookies");
    using (var connection = new SQLiteConnection($"Data Source={database};Pooling=False;"))
    {
        connection.Open();
        using var command = connection.CreateCommand();
        command.CommandText = """
            CREATE TABLE cookies (
                host_key TEXT, name TEXT, path TEXT, expires_utc INTEGER,
                is_secure INTEGER, is_httponly INTEGER, samesite INTEGER, is_persistent INTEGER
            );
            """;
        command.ExecuteNonQuery();
    }

    var empty = ReadCookies(database);
    Assert(empty.Count == 0 && empty.Error == null, "Empty database is a successful inventory result");

    using (var connection = new SQLiteConnection($"Data Source={database};Pooling=False;"))
    {
        connection.Open();
        using var command = connection.CreateCommand();
        command.CommandText = "INSERT INTO cookies VALUES ('example.test', 'test', '/', 0, 1, 1, 2, 0);";
        command.ExecuteNonQuery();
    }
    var readable = ReadCookies(database);
    Assert(readable.Count == 1 && readable.Error == null, "Readable cookie metadata remains available");

    SQLiteConnection.ClearAllPools();
    var originalBytes = File.ReadAllBytes(database);
    using (var lockedFile = new FileStream(database, FileMode.Open, FileAccess.Read, FileShare.None))
    {
        var locked = ReadCookies(database);
        Assert(locked.Count == -1 && locked.Error?.Contains("locking the database") == true,
            "Exclusive lock is reported as unavailable");
    }
    Assert(originalBytes.SequenceEqual(File.ReadAllBytes(database)), "Inventory does not modify the source database");

    var corruptDatabase = Path.Combine(testRoot, "CorruptCookies");
    File.WriteAllText(corruptDatabase, "This is not a SQLite database.");
    var corrupt = ReadCookies(corruptDatabase);
    Assert(corrupt.Count == -1 && corrupt.Error != null, "Corrupt database is reported as unavailable");

    Console.WriteLine("All 5 browser inventory regression checks passed.");

    // App Control for Business (WDAC): CiTool --list-policies --json
    var ciPolicies = SecurityCollector.ParseCiToolPolicies("""
        {"Policies":[{"BasePolicyID":"d2bda982-ccf6-4344-ac5b-0b44427b6816","FriendlyName":"Microsoft Windows Driver Policy",
          "IsAuthorized":true,"IsEnforced":true,"IsOnDisk":false,"IsSignedPolicy":true,"IsSystemPolicy":true,
          "PolicyID":"d2bda982-ccf6-4344-ac5b-0b44427b6816","Version":2814751463211012,"VersionString":"10.0.26100.4"}],
         "OperationResult":0}
        """);
    Assert(ciPolicies?.Count == 1 && ciPolicies[0].FriendlyName == "Microsoft Windows Driver Policy"
        && ciPolicies[0].Version == "10.0.26100.4" && ciPolicies[0].IsSystemPolicy == true && ciPolicies[0].IsEnforced == true,
        "CiTool policies are read with name, version and flags");
    Assert(SecurityCollector.ParseCiToolPolicies("{\"OperationResult\":-2147024891}") == null,
        "A failed CiTool call (access denied) falls back to the policy files");

    // AppLocker: Get-AppLockerPolicy -Effective -Xml
    var appLocker = SecurityCollector.ParseAppLockerPolicy("""
        <AppLockerPolicy Version="1">
          <RuleCollection Type="Exe" EnforcementMode="AuditOnly">
            <FilePathRule Id="1" Name="All files" UserOrGroupSid="S-1-1-0" Action="Allow"><Conditions /></FilePathRule>
            <FilePublisherRule Id="2" Name="Signed" UserOrGroupSid="S-1-1-0" Action="Allow"><Conditions /></FilePublisherRule>
          </RuleCollection>
          <RuleCollection Type="Script" EnforcementMode="Enabled">
            <FileHashRule Id="3" Name="Hash" UserOrGroupSid="S-1-1-0" Action="Deny"><Conditions /></FileHashRule>
          </RuleCollection>
        </AppLockerPolicy>
        """);
    Assert(appLocker.Count == 2 && appLocker[0].Type == "Exe" && appLocker[0].EnforcementMode == "AuditOnly"
        && appLocker[0].RuleCount == 2 && appLocker[1].RuleCount == 1,
        "AppLocker collections are read with mode and rule count");

    // Firewall profiles: Enabled is a GpoBoolean enum - as text now ("True"), a number in older output (1)
    bool? Fw(string json) => SecurityCollector.FirewallEnabled(System.Text.Json.JsonDocument.Parse(json).RootElement);
    Assert(Fw("{\"Enabled\":\"True\"}") == true && Fw("{\"Enabled\":\"False\"}") == false, "Firewall Enabled as text");
    Assert(Fw("{\"Enabled\":1}") == true && Fw("{\"Enabled\":0}") == false && Fw("{\"Enabled\":true}") == true,
        "Firewall Enabled as a GpoBoolean number or a boolean");
    Assert(Fw("{\"Enabled\":2}") == null && Fw("{\"Enabled\":\"NotConfigured\"}") == null && Fw("{}") == null,
        "Firewall Enabled NotConfigured or missing is unknown, not off");
    Assert(SecurityCollector.ParseAppLockerPolicy("<AppLockerPolicy Version=\"1\" />").Count == 0,
        "An empty AppLocker policy has no collections");

    ComponentLogTests.Run(testRoot);
}
finally
{
    SQLiteConnection.ClearAllPools();
    Directory.Delete(testRoot, recursive: true);
}

static (int Count, string? Error) ReadCookies(string path)
{
    var method = typeof(BrowserCollector).GetMethod("GetChromiumCookiesWithRetry", BindingFlags.NonPublic | BindingFlags.Static)!;
    var result = method.Invoke(null, new object[] { path, "TestBrowser" })!;
    return ((int)result.GetType().GetProperty("Count")!.GetValue(result)!,
        (string?)result.GetType().GetProperty("Error")!.GetValue(result));
}

static void Assert(bool condition, string message)
{
    if (!condition) throw new Exception(message);
    Console.WriteLine($"PASS: {message}");
}
