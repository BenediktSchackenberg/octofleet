using System.DirectoryServices.Protocols;
using System.Globalization;
using System.Text.RegularExpressions;
using OctofleetAgent.Service.AdDiscovery;

// AD discovery on the agent (#610): the server's policy, how the agent binds (Kerberos only, signing and sealing),
// full or delta per DC, the LDAP filter, bounded batches, paging, the scan's run against a fake directory and
// server, and what error codes mean - checked against the vendors' tables in doc-tables/, never these constants.

var windows = OperatingSystem.IsWindows();
Console.WriteLine($"culture {CultureInfo.CurrentCulture.Name}, {(windows ? "Windows" : "not Windows")}");

// ------------------------------------------------------------------------------------------------------ the policy
var none = AdPolicy.Parse("{\"enabled\": false, \"pollSeconds\": 900}");
Assert(none is { Enabled: false, Scan: null, PollSeconds: 900 }, "no assigned source: no scan");
Assert(AdPolicy.Parse("<html>Not Found</html>") == null && AdPolicy.Parse("{\"detail\": \"Not Found\"}") is { Enabled: false, Scan: null },
    "an older server or a proxy page: no policy, no query");
Assert(AdPolicy.Parse("{\"enabled\": true, \"pollSeconds\": 5}")!.PollSeconds == 60
       && AdPolicy.Parse("{\"enabled\": true, \"pollSeconds\": 999999}")!.PollSeconds == 3600,
    "the poll interval stays between a minute and an hour, whatever the server says");
const string grantJson = """
{"enabled": true, "pollSeconds": 60, "scan": {"sourceId": "s1", "scanId": "scan-1", "token": "secret-token-123456",
 "leaseSeconds": 600, "timeLimitSeconds": 1800, "baseDns": ["OU=Workstations,DC=contoso,DC=test"],
 "searchScope": "subtree", "ldapFilter": "(operatingSystem=Windows*)", "fullRequired": false, "fullReason": null,
 "cursor": {"dc": "dc1.contoso.test", "invocationId": "6f1e9c2a-0b7d-4e55-9a51-1c2d3e4f5a6b", "usn": 5000},
 "pageSize": 1000, "batchMaxObjects": 500, "batchMaxBytes": 262144}}
""";
var policy = AdPolicy.Parse(grantJson)!;
var grant = policy.Scan!;
Assert(policy.Enabled && grant.ScanId == "scan-1" && grant.Cursor!.Usn == 5000 && grant.Page == 1000
       && grant.MaxObjects == 500 && grant.MaxBytes == 262144 && grant.TimeLimit == TimeSpan.FromMinutes(30),
    "a granted scan: lease, settings, cursor and limits");
Assert(AdPolicy.Parse(grantJson.Replace("\"baseDns\": [\"OU=Workstations,DC=contoso,DC=test\"]", "\"baseDns\": []"))!.Scan == null,
    "a scan without a base DN is not run");
var greedy = AdPolicy.Parse(grantJson.Replace("\"pageSize\": 1000", "\"pageSize\": 50000")
    .Replace("\"batchMaxObjects\": 500", "\"batchMaxObjects\": 100000").Replace("\"batchMaxBytes\": 262144", "\"batchMaxBytes\": 99999999"))!.Scan!;
Assert(greedy.Page == 1000 && greedy.MaxObjects == 500 && greedy.MaxBytes == 256 * 1024,
    "page and batch limits never above 1000 / 500 objects / 256 KB, whatever the server says");

// ------------------------------------------------------------------------------------------------------ the bind
var security = AdLdapSecurity.Required;
Assert(security.AuthType == AuthType.Kerberos && security.AuthType != AuthType.Negotiate,
    "Kerberos explicitly, never Negotiate (which may choose NTLM)");
Assert(security is { Signing: true, Sealing: true, ProtocolVersion: 3, Referrals: ReferralChasingOptions.None },
    "LDAP signing and sealing on, LDAPv3, no referral chasing (a referral could lead to another server)");
using (var connection = new LdapConnection(new LdapDirectoryIdentifier("dc1.contoso.test", 389)))
{
    if (windows)
    {
        security.Apply(connection, windows: true);
        Assert(connection.AuthType == AuthType.Kerberos && connection.SessionOptions.Signing && connection.SessionOptions.Sealing
               && connection.SessionOptions.ProtocolVersion == 3, "Windows: the connection's options are Kerberos, signed and sealed");
    }
    else
    {
        var saved = Environment.GetEnvironmentVariable("LDAPSASL_SECPROPS");
        Environment.SetEnvironmentVariable("LDAPSASL_SECPROPS", null);
        var refused = Throws<AdScanException>(() => security.Apply(connection, windows: false));
        Assert(refused?.Message.Contains("minssf=56") == true, "Linux: no scan unless sealing is required through SASL (minssf=56)");
        Environment.SetEnvironmentVariable("LDAPSASL_SECPROPS", "minssf=56,maxssf=256");
        security.Apply(connection, windows: false);
        Assert(connection.AuthType == AuthType.Kerberos, "Linux: the connection binds with Kerberos (SASL GSSAPI)");
        Environment.SetEnvironmentVariable("LDAPSASL_SECPROPS", saved);
    }
}
Assert(AdLdapSecurity.LinuxSealingRequired("minssf=56") && AdLdapSecurity.LinuxSealingRequired("noanonymous, minssf=256")
       && !AdLdapSecurity.LinuxSealingRequired("minssf=1") && !AdLdapSecurity.LinuxSealingRequired("maxssf=0")
       && !AdLdapSecurity.LinuxSealingRequired(null), "SASL security properties: at least 56 bits (sealed)");

// ------------------------------------------------------------------------------------------------- full or delta
var dc1 = new DcInfo("dc1.contoso.test", "6f1e9c2a-0b7d-4e55-9a51-1c2d3e4f5a6b", 6000);
Assert(AdScanPlan.Decide(grant, dc1) == (false, null), "same DC and invocationId: delta");
Assert(AdScanPlan.Decide(grant, dc1 with { Name = "DC1.CONTOSO.TEST" }) == (false, null), "DC names compare without case");
Assert(AdScanPlan.Decide(grant, dc1 with { Name = "dc2.contoso.test" }) == (true, "dc_changed"), "another DC: full");
Assert(AdScanPlan.Decide(grant, dc1 with { InvocationId = Guid.NewGuid().ToString() }) == (true, "invocation_changed"),
    "the DC's invocationId changed (restored from backup): full");
Assert(AdScanPlan.Decide(grant, dc1 with { HighestCommittedUsn = 10 }) == (true, "usn_lower"), "a USN below the cursor: full");
Assert(AdScanPlan.Decide(grant with { FullRequired = true, FullReason = "failover" }, dc1) == (true, "failover"),
    "failover to the second node (the server says so): full");
Assert(AdScanPlan.Decide(grant with { Cursor = null }, dc1) == (true, "first"), "no cursor: full");
Assert(AdScanPlan.Filter(null, true, grant.Cursor) == "(&(objectCategory=computer))", "a full scan: computer objects");
Assert(AdScanPlan.Filter("(operatingSystem=Windows*)", false, grant.Cursor)
       == "(&(objectCategory=computer)(operatingSystem=Windows*)(uSNChanged>=5001))", "a delta: the admin filter and uSNChanged >= cursor + 1");
Assert(AdScanPlan.Attributes.SequenceEqual(new[] { "name", "dNSHostName", "operatingSystem", "lastLogonTimestamp",
        "pwdLastSet", "objectGUID", "uSNChanged", "distinguishedName" }), "exactly the computer attributes, no user attributes");

// -------------------------------------------------------------------------------------------------------- batches
var builder = new AdBatchBuilder(500, 256 * 1024);
var batches = new List<IReadOnlyList<AdComputer>>();
for (var i = 0; i < 1234; i++) if (builder.Add(Computer(i)) is { } full) batches.Add(full);
batches.Add(builder.Take());
Assert(batches.Select(b => b.Count).SequenceEqual(new[] { 500, 500, 234 }), "at most 500 objects per batch");
var wide = new AdBatchBuilder(500, 256 * 1024);
var wideBatches = new List<IReadOnlyList<AdComputer>>();
for (var i = 0; i < 300; i++)
    if (wide.Add(Computer(i) with { DistinguishedName = "CN=" + new string('x', 1900) + i }) is { } full) wideBatches.Add(full);
wideBatches.Add(wide.Take());
var largest = wideBatches.Max(b => AdBatchBuilder.EnvelopeBytes + b.Sum(AdBatchBuilder.SizeOf));
Assert(wideBatches.Count > 2 && largest <= 256 * 1024 && wideBatches.Sum(b => b.Count) == 300,
    $"at most 256 KB per batch, whichever comes first ({wideBatches.Count} batches, largest {largest} bytes)");
Assert(new AdBatchBuilder(500, 256 * 1024).Take().Count == 0, "an empty last batch is possible (a scan that found nothing)");

// ------------------------------------------------------------------------------- a scan against a fake directory
{
    var server = new FakeServer();
    var directory = new FakeDirectory(2345, dc1, server);
    var locator = new FakeLocator("dc9.contoso.test");
    var result = new AdScanRunner(locator, dc => directory.Bound(dc), server).Run(grant, "WS-A", CancellationToken.None);
    Assert(result is { Full: false, Objects: 2345, Pages: 3, Batches: 5 } && directory.BoundTo.SequenceEqual(new[] { "dc1.contoso.test" })
           && locator.Calls == 0, "delta on the cursor's DC: 2345 objects, pages of 1000, 5 batches, no DC lookup");
    Assert(server.Batches.Select(b => b.Seq).SequenceEqual(new[] { 1, 2, 3, 4, 5 }) && server.Batches.Last().Final
           && server.Batches.Take(4).All(b => !b.Final) && server.Batches.Sum(b => b.Objects.Count) == 2345,
        "batches 1..5, only the last one final, every object once");
    Assert(server.Batches.All(b => b.Dc == dc1 && !b.Full && b.Token == grant.Token && b.NodeId == "WS-A"),
        "each batch names the DC (cursor), the kind, the lease token and the node");
    Assert(directory.Filters.Single() == "(&(objectCategory=computer)(operatingSystem=Windows*)(uSNChanged>=5001))"
           && directory.PageSizes.Single() == 1000, "the delta filter and page size were used");
    Assert(directory.MaxPagesAhead <= 1, $"pages are read only as batches are acknowledged (at most one page ahead: {directory.MaxPagesAhead})");
}
{
    var server = new FakeServer();
    var directory = new FakeDirectory(10, dc1 with { Name = "dc9.contoso.test" }, server) { Unreachable = { "dc1.contoso.test" } };
    var locator = new FakeLocator("dc9.contoso.test");
    var result = new AdScanRunner(locator, dc => directory.Bound(dc), server).Run(grant, "WS-A", CancellationToken.None);
    Assert(result is { Full: true, Reason: "dc_changed" } && locator.Forced == 1 && server.Batches.All(b => b.Full),
        "the cursor's DC does not answer: another DC from the locator (rediscovered), and a full scan");
}
{
    var server = new FakeServer();
    var directory = new FakeDirectory(10, dc1, server) { Kerberos = new LdapException(49, "The supplied credential is invalid.", "80090324: LdapErr: DSID-0C09056D") };
    var locator = new FakeLocator("dc9.contoso.test");
    var failed = Throws<AdScanException>(() => new AdScanRunner(locator, dc => directory.Bound(dc), server).Run(grant, "WS-A", CancellationToken.None));
    Assert(failed is { Kind: "kerberos_failed", Code: "SEC_E_TIME_SKEW (0x80090324)" } && locator.Calls == 0,
        $"a Kerberos failure is not hidden by trying another DC ({failed?.Kind} {failed?.Code})");
    var reported = server.Failures.SingleOrDefault();
    Assert(reported is { Kind: "kerberos_failed", Dc: "dc1.contoso.test", ScanId: "scan-1" } && reported.Message.StartsWith("The clocks"),
        "... and reported to the server with its reason, the DC and the lease");
}
{
    var server = new FakeServer();
    var locator = new FakeLocator(null) { Error = new System.ComponentModel.Win32Exception(1355) };
    var failed = Throws<AdScanException>(() => new AdScanRunner(locator, _ => throw new InvalidOperationException(), server)
        .Run(grant with { Cursor = null, FullRequired = true, FullReason = "first" }, "WS-A", CancellationToken.None));
    Assert(failed is { Kind: "no_domain", Code: "ERROR_NO_SUCH_DOMAIN (1355)" } && server.Failures.Single().Kind == "no_domain",
        "no domain: reported as no_domain with the Win32 code");
}
{
    var server = new FakeServer { FailFirst = 2 };
    var slept = new List<TimeSpan>();
    var directory = new FakeDirectory(700, dc1, server);
    var result = new AdScanRunner(new FakeLocator("x"), dc => directory.Bound(dc), server, (d, _) => slept.Add(d)).Run(grant, "WS-A", CancellationToken.None);
    Assert(result.Batches == 2 && server.Attempts.Take(3).SequenceEqual(new[] { 1, 1, 1 }) && slept.Count == 2,
        "a lost answer: the same batch is sent again (the server applies it once), after a pause");
}
{
    var server = new FakeServer { Refuse = 409 };
    var directory = new FakeDirectory(10, dc1, server);
    var failed = Throws<AdScanException>(() => new AdScanRunner(new FakeLocator("x"), dc => directory.Bound(dc), server).Run(grant, "WS-A", CancellationToken.None));
    Assert(failed is { Kind: "upload_failed", Code: "HTTP 409" } && server.Attempts.Count == 1, "a refused batch ends the scan, no retry");
}
{
    var server = new FakeServer();
    var directory = new FakeDirectory(5000, dc1, server) { PageDelay = TimeSpan.FromMilliseconds(200) };
    var failed = Throws<AdScanException>(() => new AdScanRunner(new FakeLocator("x"), dc => directory.Bound(dc), server,
        timeLimit: TimeSpan.FromMilliseconds(300)).Run(grant, "WS-A", CancellationToken.None));
    Assert(failed?.Kind == "time_limit" && server.Failures.Single().Kind == "time_limit" && !server.Batches.Any(b => b.Final),
        "the time limit stops the scan, reports it and never sends a last batch (the cursor stays)");
}
{
    var server = new FakeServer();
    var directory = new FakeDirectory(0, dc1, server) { SearchError = new DirectoryOperationException(FakeResponse.Of(ResultCode.NoSuchObject, "0000208D: NameErr")) };
    var failed = Throws<AdScanException>(() => new AdScanRunner(new FakeLocator("x"), dc => directory.Bound(dc), server).Run(grant, "WS-A", CancellationToken.None));
    Assert(failed is { Kind: "ldap_error", Code: "LDAP 32 noSuchObject" }, $"a missing base DN: the DC's result code ({failed?.Code})");
}

// ---------------------------------------------------------------------------------- preview (round 2) and scope
const string previewJson = """
{"enabled": true, "pollSeconds": 900, "scan": null, "preview": {"previewId": "p1", "token": "preview-token-123456",
 "baseDns": ["OU=Workstations,DC=contoso,DC=test", "OU=Servers,DC=contoso,DC=test"], "searchScope": "subtree",
 "ldapFilter": "(operatingSystem=Windows*)", "maxRows": 50, "timeLimitSeconds": 60, "pageSize": 1000}}
""";
var previewPolicy = AdPolicy.Parse(previewJson)!;
var previewGrant = previewPolicy.Preview!;
Assert(previewPolicy.Scan == null && previewGrant is { PreviewId: "p1", Rows: 50, Page: 1000 } && previewGrant.TimeLimit == TimeSpan.FromSeconds(60),
    "a preview in the policy: what to read and its limits");
var greedyPreview = AdPolicy.Parse(previewJson.Replace("\"maxRows\": 50", "\"maxRows\": 100000")
    .Replace("\"timeLimitSeconds\": 60", "\"timeLimitSeconds\": 99999").Replace("\"pageSize\": 1000", "\"pageSize\": 50000"))!.Preview!;
Assert(greedyPreview.Rows == 50 && greedyPreview.TimeLimit == TimeSpan.FromSeconds(60) && greedyPreview.Page == 1000,
    "a preview reads at most 50 rows, pages of 1000, for at most a minute, whatever the server says");
Assert(AdPolicy.Parse(previewJson.Replace("\"token\": \"preview-token-123456\"", "\"token\": \"\""))!.Preview == null,
    "a preview without its token is not run");
Assert(AdPolicy.WakeKind == "ad-discovery", "the long-poll kind that wakes the AD poll (backend agent_wait.KINDS)");
{
    var answers = new FakePreviewServer();
    var directory = new FakeDirectory(1234, dc1, new FakeServer());
    var locator = new FakeLocator("dc1.contoso.test");
    var result = new AdPreviewRunner(locator, dc => directory.Bound(dc), answers).Run(previewGrant, "WS-A", CancellationToken.None);
    Assert(result is { Count: 2468, CountComplete: true, Error: null, Dc: "dc1.contoso.test" } && result.Rows.Count == 50
           && answers.Results.Single() == result,
        $"the count of every match under both base DNs ({result.Count}) and the first 50 rows, sent once");
    var fullFilter = AdScanPlan.Filter(previewGrant.LdapFilter, true, null);
    Assert(directory.Filters.All(f => f == fullFilter) && fullFilter == "(&(objectCategory=computer)(operatingSystem=Windows*))",
        "the same filter as a full scan, no uSNChanged");
    Assert(directory.PageSizes.SequenceEqual(new[] { 50, 1000, 1000 }) && directory.PagesRead == 1 + 2 * 2,
        $"size limit: one page of 50 for the rows (then the search ends), pages of 1000 for the count ({directory.PagesRead} pages)");
    Assert(directory.BoundTo.SequenceEqual(new[] { "dc1.contoso.test" }) && locator.Calls == 1 && locator.Forced == 0,
        "the DC from the DC locator, bound once (the scan's Connect: Kerberos, signed and sealed)");
    Assert(result.Rows[0] == new AdPreviewRow("PC-0", null, null, null), "a row: name, DNS name, OS and DN only");
}
{
    var answers = new FakePreviewServer();
    var directory = new FakeDirectory(1_000_000, dc1, new FakeServer()) { PageDelay = TimeSpan.FromMilliseconds(40) };
    var result = new AdPreviewRunner(new FakeLocator("dc1"), dc => directory.Bound(dc), answers, timeLimit: TimeSpan.FromMilliseconds(400))
        .Run(previewGrant, "WS-A", CancellationToken.None);
    Assert(result is { CountComplete: false, Error: null } && result.Count >= 1000 && result.Count < 1_000_000 && result.Rows.Count == 50,
        $"the time limit ends the count: \"at least {result.Count}\", the rows are kept");
}
{
    var answers = new FakePreviewServer();
    var directory = new FakeDirectory(10, dc1, new FakeServer()) { Kerberos = new LdapException(0x52, "A local error occurred.", "80090324: LdapErr") };
    var result = new AdPreviewRunner(new FakeLocator("dc1.contoso.test"), dc => directory.Bound(dc), answers).Run(previewGrant, "WS-A", CancellationToken.None);
    Assert(result.Error is { Kind: "kerberos_failed", Code: "SEC_E_TIME_SKEW (0x80090324)", Dc: "dc1.contoso.test" } && result.Rows.Count == 0
           && answers.Results.Count == 1, $"no ticket or a skewed clock: the scan's readable error ({result.Error?.Code})");
    var missing = new FakeDirectory(0, dc1, new FakeServer()) { SearchError = new DirectoryOperationException(FakeResponse.Of(ResultCode.NoSuchObject, "0000208D: NameErr")) };
    result = new AdPreviewRunner(new FakeLocator("dc1"), dc => missing.Bound(dc), answers).Run(previewGrant, "WS-A", CancellationToken.None);
    Assert(result.Error is { Kind: "ldap_error", Code: "LDAP 32 noSuchObject" }, "a wrong base DN: the DC's result code");
    result = new AdPreviewRunner(new FakeLocator(null) { Error = new System.ComponentModel.Win32Exception(1311) }, _ => throw new InvalidOperationException(), answers)
        .Run(previewGrant, "WS-A", CancellationToken.None);
    Assert(result.Error is { Kind: "no_domain", Code: "ERROR_NO_LOGON_SERVERS (1311)" }, "no DC found: the locator's code");
    var flaky = new FakePreviewServer { FailFirst = 1 };
    new AdPreviewRunner(new FakeLocator("dc1"), dc => new FakeDirectory(3, dc1, new FakeServer()).Bound(dc), flaky, sleep: (_, _) => { })
        .Run(previewGrant, "WS-A", CancellationToken.None);
    Assert(flaky.Attempts == 2 && flaky.Results.Count == 1, "a lost answer is sent once more");
}
if (!windows)
{
    // the preview binds through the scan's LdapAdDirectory.Connect: the same security options are applied before
    // anything goes on the wire (here: no LDAPSASL_SECPROPS, so the Linux path refuses before connecting)
    var saved = Environment.GetEnvironmentVariable("LDAPSASL_SECPROPS");
    Environment.SetEnvironmentVariable("LDAPSASL_SECPROPS", null);
    var refused = new AdPreviewRunner(new FakeLocator("dc1.contoso.test"), dc => LdapAdDirectory.Connect(dc, TimeSpan.FromSeconds(5)),
        new FakePreviewServer()).Run(previewGrant, "WS-A", CancellationToken.None);
    Assert(refused.Error is { Kind: "agent_error" } && refused.Error.Message.Contains("minssf=56"),
        "the preview's bind applies AdLdapSecurity.Required (Kerberos, sealing) like a scan");
    Environment.SetEnvironmentVariable("LDAPSASL_SECPROPS", saved);
}
{
    // node-local or domain-wide: the server fails over only for node-local causes
    var server = new FakeServer();
    var directory = new FakeDirectory(10, dc1, server) { Kerberos = new LdapException(0x52, "A local error occurred.") };
    Throws<AdScanException>(() => new AdScanRunner(new FakeLocator("x"), dc => directory.Bound(dc), server).Run(grant, "WS-A", CancellationToken.None));
    var missing = new FakeDirectory(0, dc1, server) { SearchError = new DirectoryOperationException(FakeResponse.Of(ResultCode.NoSuchObject, "x")) };
    Throws<AdScanException>(() => new AdScanRunner(new FakeLocator("x"), dc => missing.Bound(dc), server).Run(grant, "WS-A", CancellationToken.None));
    Assert(server.Failures.Select(f => f.Scope).SequenceEqual(new[] { "node", "domain" }),
        "the failure report says node (Kerberos) or domain (a missing base DN)");
}

// --------------------------------------------------------------------------------- error codes, from the doc tables
var docs = Path.Combine(AppContext.BaseDirectory, "doc-tables");
var rfc = Rows(Path.Combine(docs, "rfc4511-result-codes.txt"), @"^(\w+) \((\d+)\)$");
Assert(rfc.Count == 39 && rfc.All(r => AdErrors.LdapName(int.Parse(r[2], CultureInfo.InvariantCulture)) == r[1])
       && AdErrors.LdapResultCodes.Count == rfc.Count, "LDAP result codes: every code of RFC 4511 4.1.9 and no other");
var ms = Rows(Path.Combine(docs, "microsoft-ldap-return-values.txt"), @"^(LDAP_\w+) 0x([0-9a-f]{2})\b");
var msClient = ms.Where(r => Convert.ToInt32(r[2], 16) >= 0x51).ToList();
Assert(msClient.Count == 17 && msClient.All(r => AdErrors.WindowsClientCodes[Convert.ToInt32(r[2], 16)] == r[1])
       && AdErrors.WindowsClientCodes.Count == 17, "Windows LDAP client codes 0x51-0x61: as Microsoft lists them");
var msServer = ms.Where(r => Convert.ToInt32(r[2], 16) < 0x51).ToDictionary(r => r[1], r => Convert.ToInt32(r[2], 16));
Assert(AdErrors.LdapName(msServer["LDAP_SIZELIMIT_EXCEEDED"]) == "sizeLimitExceeded"
       && AdErrors.LdapName(msServer["LDAP_TIMELIMIT_EXCEEDED"]) == "timeLimitExceeded"
       && AdErrors.LdapName(msServer["LDAP_INVALID_CREDENTIALS"]) == "invalidCredentials"
       && AdErrors.LdapName(msServer["LDAP_STRONG_AUTH_REQUIRED"]) == "strongerAuthRequired"
       && AdErrors.LdapName(msServer["LDAP_BUSY"]) == "busy" && AdErrors.LdapName(msServer["LDAP_UNAVAILABLE"]) == "unavailable",
    "Microsoft's server codes are the RFC's");
var openldap = Rows(Path.Combine(docs, "openldap-api-error-codes.txt"), @"^(LDAP_\w+) \((-\d+)\)$");
Assert(openldap.Count == 17 && openldap.All(r => AdErrors.LdapName(int.Parse(r[2], CultureInfo.InvariantCulture)) == r[1])
       && openldap.All(r => msClient.Single(m => Convert.ToInt32(m[2], 16) == 80 - int.Parse(r[2], CultureInfo.InvariantCulture))[1] == r[1]),
    "OpenLDAP's -1..-17 (ldap.h) are Microsoft's 0x51..0x61 with the same names, as .NET reports them on Linux (80 - code)");
Assert(new LdapException(-1, "Can't contact LDAP server").ErrorCode == 81,
    "System.DirectoryServices.Protocols reports OpenLDAP's LDAP_SERVER_DOWN (-1) as 81 (0x51)");
var sspi = Rows(Path.Combine(docs, "microsoft-sspi-codes.txt"), @"^(SEC_E_\w+) 0x([0-9A-F]{8}) (.+)$");
Assert(sspi.Count == 10 && sspi.All(r => AdErrors.SspiCodes[Convert.ToUInt32(r[2], 16)] == (r[1], r[3]))
       && AdErrors.SspiCodes.Count == 10, "SSPI codes: names and texts as Microsoft lists them");
var win32 = Rows(Path.Combine(docs, "microsoft-system-error-codes.txt"), @"^(ERROR_\w+) (\d+) (.+)$");
Assert(win32.Count == 6 && win32.All(r => AdErrors.Win32Codes[int.Parse(r[2], CultureInfo.InvariantCulture)] == (r[1], r[3]))
       && AdErrors.Win32Codes.Count == 6, "Win32 codes of the DC locator: names and texts as Microsoft lists them");

int Code(string table, string name) => int.Parse(File.ReadLines(Path.Combine(docs, table))
    .Select(line => Regex.Match(line, $@"^{name} \(?(-?\d+)\)?")).Single(m => m.Success).Groups[1].Value, CultureInfo.InvariantCulture);
int Hex(string name) => Convert.ToInt32(ms.Single(r => r[1] == name)[2], 16);
Assert(AdErrors.Bind(new LdapException(Hex("LDAP_SERVER_DOWN"), "The LDAP server is unavailable."), "dc1").Kind == "dc_unreachable"
       && AdErrors.Bind(new LdapException(Code("openldap-api-error-codes.txt", "LDAP_SERVER_DOWN"), "Can't contact LDAP server"), "dc1").Kind == "dc_unreachable"
       && AdErrors.Bind(new LdapException(Hex("LDAP_CONNECT_ERROR"), "x"), "dc1").Code == "LDAP 0x5b LDAP_CONNECT_ERROR",
    "a DC that does not answer: dc_unreachable, Windows and Linux codes");
Assert(AdErrors.Bind(new LdapException(Hex("LDAP_LOCAL_ERROR"), "A local error occurred."), "dc1") is { Kind: "kerberos_failed", Code: "LDAP 0x52 LDAP_LOCAL_ERROR" }
       && AdErrors.Bind(new LdapException(Code("openldap-api-error-codes.txt", "LDAP_LOCAL_ERROR"), "SASL(-1): generic failure: GSSAPI Error"), "dc1").Kind == "kerberos_failed"
       && AdErrors.Bind(new LdapException(Code("rfc4511-result-codes.txt", "invalidCredentials"), "x"), "dc1").Code == "LDAP 49 invalidCredentials",
    "a failed bind: kerberos_failed with its code");
Assert(AdErrors.Search(new DirectoryOperationException(FakeResponse.Of((ResultCode)Code("rfc4511-result-codes.txt", "sizeLimitExceeded"), "")), "dc1").Kind == "size_limit"
       && AdErrors.Search(new DirectoryOperationException(FakeResponse.Of((ResultCode)Code("rfc4511-result-codes.txt", "adminLimitExceeded"), "")), "dc1").Kind == "size_limit"
       && AdErrors.Search(new DirectoryOperationException(FakeResponse.Of((ResultCode)Code("rfc4511-result-codes.txt", "timeLimitExceeded"), "")), "dc1").Kind == "time_limit"
       && AdErrors.Search(new LdapException(Hex("LDAP_TIMEOUT"), "x"), "dc1").Kind == "dc_unreachable",
    "limits have their own kind; a client timeout is an unreachable DC");
AdScanException DcSays(string name) =>
    AdErrors.Search(new DirectoryOperationException(FakeResponse.Of((ResultCode)Code("rfc4511-result-codes.txt", name), "")), "dc1");
Assert(!DcSays("noSuchObject").NodeLocal && !DcSays("invalidDNSyntax").NodeLocal && !DcSays("insufficientAccessRights").NodeLocal
       && !DcSays("sizeLimitExceeded").NodeLocal && !DcSays("adminLimitExceeded").NodeLocal
       && !AdErrors.Search(new LdapException(Hex("LDAP_FILTER_ERROR"), "Bad search filter"), "dc1").NodeLocal
       && !AdErrors.Search(new LdapException(Code("openldap-api-error-codes.txt", "LDAP_FILTER_ERROR"), "Bad search filter"), "dc1").NodeLocal,
    "domain-wide, no failover: a missing or malformed base DN, no access, the DC's limits, a bad filter (Windows and Linux codes)");
Assert(DcSays("operationsError").NodeLocal && DcSays("timeLimitExceeded").NodeLocal && DcSays("busy").NodeLocal
       && AdErrors.Search(new LdapException(Hex("LDAP_SERVER_DOWN"), "x"), "dc1").NodeLocal
       && AdErrors.Bind(new LdapException(Hex("LDAP_LOCAL_ERROR"), "x"), "dc1").NodeLocal
       && AdErrors.Locate(new System.ComponentModel.Win32Exception(Code("microsoft-system-error-codes.txt", "ERROR_NO_LOGON_SERVERS"))).NodeLocal
       && new AdScanException("upload_failed", null, "x").NodeLocal && new AdScanException("time_limit", null, "x").NodeLocal,
    "node-local, failover: Kerberos, a DC not reachable or not found from this node, its time limit, its upload, a DC error that another DC may not have");
Assert(AdErrors.DomainWide.All(name => rfc.Any(r => r[1] == name) || ms.Any(r => r[1] == name)),
    "every domain-wide name is in RFC 4511 or Microsoft's table");
Assert(AdErrors.Locate(new System.ComponentModel.Win32Exception(Code("microsoft-system-error-codes.txt", "ERROR_NETWORK_UNREACHABLE"))).Kind == "dc_unreachable"
       && AdErrors.Locate(new System.ComponentModel.Win32Exception(Code("microsoft-system-error-codes.txt", "ERROR_NO_LOGON_SERVERS"))).Code == "ERROR_NO_LOGON_SERVERS (1311)"
       && AdErrors.Locate(new InvalidOperationException("Current security context is not associated with an Active Directory domain or forest."))
           is { Kind: "no_domain", Code: "InvalidOperationException" }, "the DC locator: no domain / unreachable with the Win32 code");
Assert(AdErrors.Join("The object does not exist. x", "x") == "The object does not exist. x"
       && AdErrors.Join("The object does not exist.", "The object does not exist. acl_read: y") == "The object does not exist. acl_read: y"
       && AdErrors.Join("A local error occurred.", "80090324: LdapErr") == "A local error occurred. 80090324: LdapErr"
       && AdErrors.Join("a", null) == "a", "the library's and the DC's text once each");
Assert(AdErrors.LdapCode(12345) == "LDAP 12345", "an unknown code is shown as a number, never given a made-up name");

// ---------------------------------------------------------------------------- the service loop survives failures
// The server hanging (2026-12-21) stopped every Windows agent: the HTTP client's timeout is a TaskCanceledException,
// the old filter `ex is not OperationCanceledException` let it out of ExecuteAsync, and StopHost ended the agent.
{
    using var listener = new System.Net.Sockets.TcpListener(System.Net.IPAddress.Loopback, 0); // accepts, never answers
    listener.Start();
    var port = ((System.Net.IPEndPoint)listener.LocalEndpoint).Port;
    using var slow = new HttpClient { Timeout = TimeSpan.FromMilliseconds(200) };
    using var stop = new CancellationTokenSource();
    var rounds = 0; var waits = new List<TimeSpan>(); var failed = new List<Exception>();
    var loop = AdDiscoveryLoop.RunAsync(async ct =>
        {
            rounds++;
            if (rounds == 1) await slow.GetAsync($"http://127.0.0.1:{port}/api/v1/agent/ad-discovery/policy/X", ct);
            if (rounds == 2) throw new InvalidOperationException("server error");
            stop.Cancel();
            return TimeSpan.FromSeconds(7);
        },
        (wait, ct) => { waits.Add(wait); return Task.CompletedTask; },
        ex => failed.Add(ex), stop.Token);
    var ended = await Task.WhenAny(loop, Task.Delay(TimeSpan.FromSeconds(20))) == loop;
    Assert(ended && loop.IsCompletedSuccessfully && rounds == 3 && failed.Count == 2 && failed[0] is TaskCanceledException
           && waits.SequenceEqual(new[] { AdDiscoveryLoop.AfterFailure, AdDiscoveryLoop.AfterFailure, TimeSpan.FromSeconds(7) }),
        "the loop goes on after the server's timeout (TaskCanceledException) and an error, waits 15 min after each, ends only when the agent stops");
    using var stopNow = new CancellationTokenSource();
    var waited = AdDiscoveryLoop.RunAsync(ct => Task.FromResult(TimeSpan.FromMinutes(1)),
        async (wait, ct) => { stopNow.Cancel(); await Task.Delay(wait, ct); }, _ => { }, stopNow.Token);
    var stoppedInWait = await Task.WhenAny(waited, Task.Delay(TimeSpan.FromSeconds(20))) == waited;
    Assert(stoppedInWait && waited.IsCompletedSuccessfully, "stopping the agent during the wait ends the loop without an exception");
}

Console.WriteLine(failures == 0 ? "All AD discovery tests passed" : $"{failures} AD discovery test(s) failed");
return failures == 0 ? 0 : 1;

static AdComputer Computer(int i) => new(new Guid(i, 0, 0, new byte[8]).ToString(), $"PC-{i:00000}", $"pc-{i:00000}.contoso.test",
    "Windows 11 Enterprise", 134000000000000000, 134000000000000000, 1000 + i, $"CN=PC-{i:00000},OU=Workstations,DC=contoso,DC=test");

static List<string[]> Rows(string path, string pattern) => File.ReadLines(path)
    .Where(line => line.Length > 0 && !line.StartsWith('#'))
    .Select(line => Regex.Match(line, pattern))
    .Select(m => m.Success ? m.Groups.Cast<Group>().Select(g => g.Value).ToArray() : throw new FormatException(path))
    .ToList();

static T? Throws<T>(Action action) where T : Exception
{
    try { action(); }
    catch (T ex) { return ex; }
    catch (Exception ex) { Console.WriteLine($"     threw {ex.GetType().Name}: {ex.Message}"); return null; }
    return null;
}

void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

partial class Program { static int failures; }

sealed class FakeLocator(string? dc) : IAdDcLocator
{
    public int Calls, Forced;
    public Exception? Error;
    public string Locate(bool forceRediscovery)
    {
        Calls++;
        if (forceRediscovery) Forced++;
        if (Error != null) throw Error;
        return dc!;
    }
}

sealed class FakePreviewServer : IAdPreviewServer
{
    public readonly List<AdPreviewResult> Results = new();
    public int Attempts, FailFirst;
    public void Answer(AdPreviewResult result, CancellationToken ct)
    {
        Attempts++;
        if (FailFirst-- > 0) throw new AdUploadException("connection reset", true);
        Results.Add(result);
    }
}

sealed class FakeServer : IAdScanServer
{
    public readonly List<AdBatch> Batches = new();
    public readonly List<AdFailure> Failures = new();
    public readonly List<int> Attempts = new();
    public int FailFirst;
    public int? Refuse;
    public void Send(AdBatch batch, CancellationToken ct)
    {
        Attempts.Add(batch.Seq);
        if (Refuse is int status) throw new AdUploadException($"HTTP {status}", false, status);
        if (FailFirst-- > 0) throw new AdUploadException("connection reset", true);
        Batches.Add(batch);
    }
    public void Fail(AdFailure failure, CancellationToken ct) => Failures.Add(failure);
}

/// <summary>A directory of <c>count</c> computers in pages; records the binds, filters and how far reading runs ahead
/// of the acknowledged batches</summary>
sealed class FakeDirectory(int count, DcInfo dc, FakeServer server) : IAdDirectory
{
    public readonly List<string> BoundTo = new();
    public readonly HashSet<string> Unreachable = new(StringComparer.OrdinalIgnoreCase);
    public readonly List<string> Filters = new();
    public readonly List<int> PageSizes = new();
    public LdapException? Kerberos;
    public Exception? SearchError;
    public TimeSpan PageDelay;
    public int MaxPagesAhead, PagesRead;

    public IAdDirectory Bound(string name)
    {
        if (Unreachable.Contains(name)) throw AdErrors.Bind(new LdapException(0x51, "The LDAP server is unavailable."), name);
        if (Kerberos != null) throw AdErrors.Bind(Kerberos, name);
        BoundTo.Add(name);
        return this;
    }

    public DcInfo ReadDc() => dc;

    public IEnumerable<IReadOnlyList<AdComputer>> Search(string baseDn, string scope, string filter, int pageSize, CancellationToken ct)
    {
        Filters.Add(filter);
        PageSizes.Add(pageSize);
        if (SearchError != null) throw SearchError;
        for (var start = 0; start < count; start += pageSize)
        {
            ct.ThrowIfCancellationRequested();
            if (PageDelay > TimeSpan.Zero) Task.Delay(PageDelay, ct).Wait(ct);
            // objects handed out minus objects the server acknowledged, in pages
            var acknowledged = server.Batches.Sum(b => b.Objects.Count);
            MaxPagesAhead = Math.Max(MaxPagesAhead, (start - acknowledged) / pageSize);
            var page = new List<AdComputer>();
            for (var i = start; i < Math.Min(count, start + pageSize); i++)
                page.Add(new AdComputer(new Guid(i, 0, 0, new byte[8]).ToString(), $"PC-{i}", null, null, null, null, i, null));
            PagesRead++;
            yield return page;
        }
    }

    public void Dispose() { }
}

/// <summary>A DC's answer with a result code: SearchResponse has only an internal constructor
/// (dn, controls, result, message, referral), so the test makes one through it</summary>
static class FakeResponse
{
    public static DirectoryResponse Of(ResultCode code, string message) =>
        (DirectoryResponse)Activator.CreateInstance(typeof(SearchResponse),
            System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic, null,
            new object?[] { "", Array.Empty<DirectoryControl>(), code, message, Array.Empty<Uri>() }, null)!;
}
