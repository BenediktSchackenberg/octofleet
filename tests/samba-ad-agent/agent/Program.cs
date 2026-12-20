using System.Diagnostics;
using System.DirectoryServices.Protocols;
using System.Globalization;
using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text.Json;
using Npgsql;
using OctofleetAgent.Service.AdDiscovery;

// AD discovery through the agent against a real directory (tests/samba-ad-agent/run.sh): Samba AD (EXAMPLE.TEST), the
// agent's LDAP code bound with Kerberos as the machine account WS-A$ (keytab -> kinit), sealed (SASL minssf=56), the
// real backend and database. `test`: the checks, one line each (PASS/FAIL). `measure`: full, second full and delta
// scans of the directory with timings (one MEASURE line of JSON).

var mode = args.Length > 0 ? args[0] : "test";
var env = (string name) => Environment.GetEnvironmentVariable(name) ?? throw new InvalidOperationException($"{name} is not set");
var dc = env("SAMBA_DC");
var computers = int.Parse(env("COMPUTERS"), CultureInfo.InvariantCulture);
var expected = computers; // the base DN is OU=Workstations: the PCs, not the servers
var api = new Api(env("BACKEND_URL"), env("API_KEY"));
await api.LoginAsync();
var db = env("DB_URL");
var a = await api.NodeAsync("WS-A");
var b = await api.NodeAsync("WS-B");
var sourceId = await api.CreateSourceAsync(new[] { a, b }, "OU=Workstations,DC=example,DC=test");
Console.WriteLine($"source {sourceId}, nodes {a} {b}, {computers} computers");

if (mode == "measure")
{
    var full = Measure("WS-A");
    await Sql($"UPDATE discovery_sources SET last_full_at = NULL, scan_requested = true WHERE id = '{sourceId}'");
    var full2 = Measure("WS-A");
    var changed = Math.Min(100, computers);
    var modify = Stopwatch.StartNew();
    for (var i = 1; i <= changed; i++) Modify(i, $"Windows 11 Enterprise {i % 7}");
    modify.Stop();
    await api.ScanNowAsync(sourceId);
    var deltaScan = Measure("WS-A");
    var hosts = await Scalar($"SELECT count(*) FROM discovery_hosts WHERE source_id = '{sourceId}'");
    // a preview of the whole OU (count of every match without attributes, 50 rows), request to read
    var previewClock = Stopwatch.StartNew();
    var previewAnswer = await Preview(new { nodeIds = new[] { a }, baseDns = new[] { "OU=Workstations,DC=example,DC=test" } }, "WS-A");
    var previewMeasured = new { seconds = Math.Round(previewClock.Elapsed.TotalSeconds, 2), count = previewAnswer.GetProperty("count").GetInt32(),
                        complete = previewAnswer.GetProperty("countComplete").GetBoolean() };
    // deleting the source: the count for the confirmation, then the delete (every entry is only this source's)
    var impactClock = Stopwatch.StartNew();
    var impact = await api.DeleteImpactAsync(sourceId);
    var impactMs = Math.Round(impactClock.Elapsed.TotalMilliseconds, 1);
    var deleteClock = Stopwatch.StartNew();
    await api.DeleteSourceAsync(sourceId);
    var deleted = new { impactMs, deleteMs = Math.Round(deleteClock.Elapsed.TotalMilliseconds, 1), remove = impact.GetProperty("remove").GetInt32(),
                        left = await Scalar("SELECT count(*) FROM discovery_hosts") };
    Console.WriteLine("MEASURE " + JsonSerializer.Serialize(new { computers, hosts, full, full2, changed, delta = deltaScan, preview = previewMeasured, deleted }));
    return 0;
}

// ---------------------------------------------------------------------------------------------------------- test
// 0. preview, nothing saved: the same Kerberos, sealed query with a size limit, through the server and back
var windows10 = Enumerable.Range(1, computers).Count(i => i != 2 && i % 3 == 0); // provision.sh: every third is Windows 10
var preview = await Preview(new { nodeIds = new[] { a }, baseDns = new[] { "OU=Workstations,DC=example,DC=test", "OU=Servers,DC=example,DC=test" },
    ldapFilter = "(operatingSystem=Windows 10*)" }, "WS-A");
Check(preview.GetProperty("status").GetString() == "done" && preview.GetProperty("count").GetInt32() == windows10
      && preview.GetProperty("countComplete").GetBoolean() && preview.GetProperty("dc").GetString() == dc
      && preview.GetProperty("node").GetString() == "ws-a"
      && preview.GetProperty("rows").EnumerateArray().Count() == Math.Min(50, windows10)
      && preview.GetProperty("rows").EnumerateArray().All(r => r.GetProperty("operatingSystem").GetString() == "Windows 10 Enterprise"),
    $"preview of a filter over two base DNs (not saved): {preview.GetProperty("count")} of {windows10} computers, the DC and the rows, Kerberos and sealed");
var servers = await Preview(new { nodeIds = new[] { a, b }, sourceId = sourceId, baseDns = new[] { "OU=Servers,DC=example,DC=test" } }, "WS-A");
Check(servers.GetProperty("count").GetInt32() == 2
      && servers.GetProperty("rows").EnumerateArray().Select(r => r.GetProperty("name").GetString()).OrderBy(x => x).SequenceEqual(new[] { "SRV-01", "SRV-02" }),
    "preview of another base DN: SRV-01 and SRV-02");
Check(await Scalar($"SELECT count(*) FROM discovery_hosts WHERE source_id = '{sourceId}'") == 0
      && await Scalar("SELECT count(*) FROM discovery_agent_previews") == 0,
    "a preview stores nothing: no discovered entry, the request and its rows deleted after the read");
var wrongDn = await Preview(new { nodeIds = new[] { a }, baseDns = new[] { "OU=Missing,DC=example,DC=test" } }, "WS-A");
Check(wrongDn.GetProperty("status").GetString() == "failed" && wrongDn.GetProperty("error").GetString()!.Contains("LDAP 32 noSuchObject"),
    $"preview of a wrong base DN: {wrongDn.GetProperty("error").GetString()}");
var noTicketPreview = await Preview(new { nodeIds = new[] { a }, baseDns = new[] { "OU=Workstations,DC=example,DC=test" } }, "WS-A", "/tmp/no-ticket.ccache");
Check(noTicketPreview.GetProperty("status").GetString() == "failed"
      && noTicketPreview.GetProperty("error").GetString()!.StartsWith("Kerberos authentication with the computer account failed (node ws-a, DC dc1.example.test)"),
    $"preview without a Kerberos ticket: {noTicketPreview.GetProperty("error").GetString()}");

// 1. full scan: Kerberos as WS-A$, sealed; every computer arrives, in batches; the cursor is the DC's
var first = Agent("WS-A");
Check(first is { Full: true, Reason: "first" } && first.Objects == expected && first.Dc.Name == dc,
    $"full scan with Kerberos (machine account) and sealing: {first.Objects} of {expected} objects from {first.Dc.Name}");
Check(Guid.TryParse(first.Dc.InvocationId, out _) && first.Dc.HighestCommittedUsn > 0,
    $"the DC's invocationId ({first.Dc.InvocationId}) and highestCommittedUSN ({first.Dc.HighestCommittedUsn}) are read");
var status = await api.AgentSourceAsync(sourceId);
Check(status.GetProperty("cursorDc").GetString() == dc && status.GetProperty("lastObjects").GetInt32() == expected
      && status.GetProperty("lastFull").GetBoolean() && status.GetProperty("cursorUsn").GetInt64() == first.Dc.HighestCommittedUsn,
    "the server's cursor: DC, highestCommittedUSN, last scan counts");
Check(await Scalar($"SELECT count(*) FROM discovery_hosts WHERE source_id = '{sourceId}'") == expected
      && await Scalar($"SELECT count(*) FROM discovery_hosts WHERE source_id = '{sourceId}' AND ou LIKE 'CN=PC-00001,OU=Lab,OU=Workstations,%'") == 1
      && await Scalar($"SELECT count(*) FROM discovery_hosts WHERE source_id = '{sourceId}' AND (object_guid IS NULL OR fqdn IS NULL OR last_logon IS NULL)") == 0,
    "stored: one row per objectGUID, OU from the DN, DNS name and lastLogonTimestamp");
Check((await api.WithoutAgentAsync("pc-00003")) == 1, "the computers are listed under Without agent");

// 2. delta: three computers change; only they are read, the cursor moves
for (var i = 3; i <= 5; i++) Modify(i, "Windows 11 Pro");
await api.ScanNowAsync(sourceId);
var delta = Agent("WS-A");
Check(delta is { Full: false, Objects: 3 } && delta.Dc.HighestCommittedUsn > first.Dc.HighestCommittedUsn,
    $"delta scan after 3 changes: {delta.Objects} objects (uSNChanged >= cursor + 1)");
Check(await Scalar($"SELECT count(*) FROM discovery_hosts WHERE source_id = '{sourceId}' AND os_name = 'Windows 11 Pro'") == 3
      && await Scalar($"SELECT count(*) FROM discovery_hosts WHERE source_id = '{sourceId}'") == expected,
    "the changes are stored, nothing removed by a delta");

// 3. the cursor's DC is down: the locator's DC, and a full scan (another DC)
await Sql($"UPDATE discovery_agent_state SET cursor_dc = 'dc2.example.test' WHERE source_id = '{sourceId}'");
await api.ScanNowAsync(sourceId);
var moved = Agent("WS-A");
Check(moved is { Full: true, Reason: "dc_changed" } && moved.Dc.Name == dc,
    $"the cursor's DC does not answer: the DC locator's DC and a full scan ({moved.Reason})");

// 4. the DC's invocationId changed (a restore from backup): full scan
await Sql($"UPDATE discovery_agent_state SET cursor_invocation_id = '{Guid.NewGuid()}' WHERE source_id = '{sourceId}'");
await api.ScanNowAsync(sourceId);
var restored = Agent("WS-A");
Check(restored is { Full: true, Reason: "invocation_changed" }, $"another invocationId: full scan ({restored.Reason})");

// 5. a full scan removes what is gone from AD
Delete(5);
await Sql($"UPDATE discovery_sources SET last_full_at = now() - interval '2 days', scan_requested = true WHERE id = '{sourceId}'");
var daily = Agent("WS-A");
Check(daily is { Full: true, Reason: "daily" } && daily.Objects == expected - 1
      && await Scalar($"SELECT count(*) FROM discovery_hosts WHERE source_id = '{sourceId}'") == expected - 1,
    "the daily full scan removes a computer deleted from AD");

// 6. failover: the first node is offline, the second runs the scan, full
await Sql("UPDATE nodes SET last_seen = now() - interval '2 hours' WHERE node_id = 'WS-A'");
await api.ScanNowAsync(sourceId);
Check((await api.PolicyAsync("WS-A")).Scan != null, "the first node still gets a scan when it asks itself (it is online then)");
await Sql($"UPDATE discovery_agent_state SET lease_expires_at = now() - interval '1 second' WHERE source_id = '{sourceId}'");
await Sql($"UPDATE discovery_sources SET scan_requested = true WHERE id = '{sourceId}'");
var failover = Agent("WS-B", "/tmp/ws-b.ccache");
Check(failover is { Full: true, Reason: "failover" } && failover.Objects == expected - 1,
    $"failover to the second node (machine account WS-B$, its own ticket): full scan ({failover.Reason})");
await Sql("UPDATE nodes SET last_seen = now() WHERE node_id = 'WS-A'");
// the crashed lease made it a failover for this interval; in the next interval the first node is tried first again
await Sql($"UPDATE discovery_agent_state SET failover_at = now() - interval '2 hours' WHERE source_id = '{sourceId}'");
await api.ScanNowAsync(sourceId);
Check((await api.PolicyAsync("WS-B")).Scan == null, "the next interval: back to the first node once it is online");
var back = Agent("WS-A");
Check(back is { Full: true, Reason: "failover" } && back.Objects == expected - 1,
    $"... which scans in full (the cursor was the second node's): {back.Reason}");

// 7. without a Kerberos ticket: no other method, a readable reason on the source row - and, node-local, the fallback
// node takes the next attempt after the retry delay
await api.ScanNowAsync(sourceId);
var noTicket = Fails("WS-A", "/tmp/no-ticket.ccache");
var row = await api.SourceRowAsync(sourceId);
Check(noTicket?.Kind == "kerberos_failed" && row.GetProperty("last_error").GetString()!.StartsWith("Kerberos authentication with the computer account failed (node ws-a, DC dc1.example.test)"),
    $"no Kerberos ticket: the bind fails (no other method is tried) and the row says why: {row.GetProperty("last_error").GetString()}");
Check((await api.PolicyAsync("WS-A")).Scan == null && (await api.PolicyAsync("WS-B")).Scan == null,
    "node-local failure: nobody scans within the retry delay (both nodes online)");
await Sql($"UPDATE discovery_agent_state SET retry_at = now() - interval '1 second' WHERE source_id = '{sourceId}'");
Check((await api.PolicyAsync("WS-A")).Scan == null, "the failed first node does not take the retry back");
var retry = (await api.PolicyAsync("WS-B")).Scan ?? throw new InvalidOperationException("no retry granted to WS-B");
status = await api.AgentSourceAsync(sourceId);
var failoverText = status.GetProperty("failover").ValueKind == JsonValueKind.Object
    ? $"running on {status.GetProperty("scanningNode").GetString()}: {status.GetProperty("failover").GetProperty("from").GetString()} failed - {status.GetProperty("failover").GetProperty("reason").GetString()}" : "no failover";
Check(failoverText.StartsWith("running on ws-b: ws-a failed - Kerberos authentication with the computer account failed: "),
    $"the row: {failoverText}");
var fallbackScan = RunGrant("WS-B", retry, "/tmp/ws-b.ccache");
row = await api.SourceRowAsync(sourceId);
Check(fallbackScan is { Full: true, Reason: "failover" } && fallbackScan.Objects == expected - 1 && row.GetProperty("last_error").ValueKind == JsonValueKind.Null
      && (await api.AgentSourceAsync(sourceId)).GetProperty("lastNode").GetString() == "ws-b",
    $"the fallback node scans with its own ticket ({(fallbackScan.Full ? "full" : "delta")}, {fallbackScan.Objects} objects) and the error is gone");

// 8. a base DN that does not exist: the DC's result code on the row; domain-wide, so no failover
await Sql($"UPDATE discovery_agent_state SET failover_node_id = NULL, failover_from_node_id = NULL, failover_reason = NULL, failover_at = NULL WHERE source_id = '{sourceId}'");
await api.PatchSourceAsync(sourceId, new { baseDns = new[] { "OU=Missing,DC=example,DC=test" } });
var missing = Fails("WS-A");
row = await api.SourceRowAsync(sourceId);
Check(missing is { Kind: "ldap_error", Code: "LDAP 32 noSuchObject", NodeLocal: false } && row.GetProperty("last_error").GetString()!.Contains("LDAP 32 noSuchObject"),
    $"a missing base DN: {row.GetProperty("last_error").GetString()}");
await Sql($"UPDATE discovery_agent_state SET retry_at = now() - interval '1 second' WHERE source_id = '{sourceId}' AND retry_at IS NOT NULL");
Check(await Scalar($"SELECT count(*) FROM discovery_agent_state WHERE source_id = '{sourceId}' AND failover_node_id IS NULL") == 1
      && (await api.PolicyAsync("WS-B")).Scan == null && (await api.AgentSourceAsync(sourceId)).GetProperty("failover").ValueKind == JsonValueKind.Null,
    "domain-wide: no failover to the second node, no retry");
Check(await Scalar($"SELECT count(*) FROM discovery_hosts WHERE source_id = '{sourceId}'") == expected - 1,
    "a failed scan removes nothing");

Console.WriteLine(failures == 0 ? "All Samba AD agent tests passed" : $"{failures} Samba AD agent test(s) failed");
return failures == 0 ? 0 : 1;

// --------------------------------------------------------------------------------------------------------- helpers
AdScanResult Agent(string node, string? ccache = null) => Run(node, ccache, out _);

AdScanException? Fails(string node, string? ccache = null)
{
    try { Run(node, ccache, out _); return null; }
    catch (AdScanException ex) { Console.WriteLine($"     {ex.Kind} {ex.Code}: {ex.Message}"); return ex; }
}

AdScanResult Run(string node, string? ccache, out TimedServer timed)
{
    var grant = api.PolicyAsync(node).GetAwaiter().GetResult().Scan
        ?? throw new InvalidOperationException($"no scan granted to {node}");
    timed = new TimedServer(api.Agent);
    var server = timed;
    return WithTicket(ccache, () => new AdScanRunner(new FixedLocator(dc),
        name => LdapAdDirectory.Connect(name, TimeSpan.FromMinutes(2), windows: false), server).Run(grant, node, CancellationToken.None));
}

AdScanResult RunGrant(string node, AdScanGrant grant, string? ccache) =>
    WithTicket(ccache, () => new AdScanRunner(new FixedLocator(dc),
        name => LdapAdDirectory.Connect(name, TimeSpan.FromMinutes(2), windows: false), api.Agent).Run(grant, node, CancellationToken.None));

// libkrb5 reads the native environment; Environment.SetEnvironmentVariable does not change it on Linux
T WithTicket<T>(string? ccache, Func<T> work)
{
    var saved = Environment.GetEnvironmentVariable("KRB5CCNAME");
    if (ccache != null) Native.setenv("KRB5CCNAME", "FILE:" + ccache, 1);
    try { return work(); }
    finally { if (saved != null) Native.setenv("KRB5CCNAME", saved, 1); else Native.unsetenv("KRB5CCNAME"); }
}

// A preview as the UI asks for it: the admin's request, the node's policy poll, the agent's preview code against the
// DC (Kerberos, sealed), the admin's read of the answer. Prints the round trip.
async Task<JsonElement> Preview(object body, string node, string? ccache = null)
{
    var clock = Stopwatch.StartNew();
    var id = (await api.RequestPreviewAsync(body)).GetProperty("id").GetString()!;
    var grant = (await api.PolicyAsync(node)).Preview ?? throw new InvalidOperationException($"no preview for {node}");
    var result = WithTicket(ccache, () => new AdPreviewRunner(new FixedLocator(dc),
        name => LdapAdDirectory.Connect(name, grant.TimeLimit, windows: false), api.Agent).Run(grant, node, CancellationToken.None));
    var answer = await api.ReadPreviewAsync(id);
    Console.WriteLine($"     preview {answer.GetProperty("status").GetString()}: {result.Count} objects, {result.Rows.Count} rows, " +
                      $"request to answer {clock.ElapsedMilliseconds} ms (node polling at once)");
    return answer;
}

object Measure(string node)
{
    using var process = Process.GetCurrentProcess();
    GC.Collect();
    process.Refresh();
    var baseline = process.WorkingSet64;
    var cpu = process.TotalProcessorTime;
    long peak = baseline, heapPeak = GC.GetTotalMemory(false);
    using var sampling = new CancellationTokenSource();
    var sampler = Task.Run(async () =>
    {
        while (!sampling.IsCancellationRequested)
        {
            process.Refresh();
            peak = Math.Max(peak, process.WorkingSet64);
            heapPeak = Math.Max(heapPeak, GC.GetTotalMemory(false));
            try { await Task.Delay(20, sampling.Token); } catch (OperationCanceledException) { }
        }
    });
    var result = Run(node, null, out var timed);
    sampling.Cancel();
    sampler.Wait();
    process.Refresh();
    var ingest = timed.Milliseconds.OrderBy(x => x).ToArray();
    double P(double q) => ingest[Math.Min(ingest.Length - 1, (int)Math.Ceiling(q * ingest.Length) - 1)];
    return new
    {
        kind = result.Full ? "full" : "delta", result.Objects, result.Pages, result.Batches,
        seconds = Math.Round(result.Duration.TotalSeconds, 2),
        agentCpuSeconds = Math.Round((process.TotalProcessorTime - cpu).TotalSeconds, 2),
        baselineMb = Math.Round(baseline / 1048576.0, 1), peakWorkingSetMb = Math.Round(peak / 1048576.0, 1),
        peakManagedHeapMb = Math.Round(heapPeak / 1048576.0, 1),
        ingestTotalSeconds = Math.Round(ingest.Sum() / 1000.0, 2), ingestP50Ms = Math.Round(P(0.5), 1),
        ingestP95Ms = Math.Round(P(0.95), 1), ingestMaxMs = Math.Round(ingest.Max(), 1),
        rowsPerSecond = ingest.Sum() > 0 ? Math.Round(result.Objects / (ingest.Sum() / 1000.0)) : 0,
    };
}

// LDAPS simple bind as the domain admin (test only, LDAPTLS_REQCERT=never in run.sh) to change the directory
LdapConnection AdminLdap()
{
    var connection = new LdapConnection(new LdapDirectoryIdentifier(dc, 636), new NetworkCredential("Administrator@EXAMPLE.TEST", env("SAMBA_ADMIN_PASS")), AuthType.Basic);
    connection.SessionOptions.SecureSocketLayer = true;
    connection.SessionOptions.ProtocolVersion = 3;
    connection.Bind();
    return connection;
}

void Modify(int i, string os)
{
    using var connection = AdminLdap();
    var ou = i == 1 ? "OU=Lab,OU=Workstations" : "OU=Workstations";
    connection.SendRequest(new ModifyRequest($"CN=PC-{i:00000},{ou},DC=example,DC=test", DirectoryAttributeOperation.Replace, "operatingSystem", os));
}

void Delete(int i)
{
    using var connection = AdminLdap();
    connection.SendRequest(new DeleteRequest($"CN=PC-{i:00000},OU=Workstations,DC=example,DC=test"));
}

async Task Sql(string sql)
{
    await using var connection = new NpgsqlConnection(db);
    await connection.OpenAsync();
    await using var command = new NpgsqlCommand(sql, connection);
    await command.ExecuteNonQueryAsync();
}

async Task<long> Scalar(string sql)
{
    await using var connection = new NpgsqlConnection(db);
    await connection.OpenAsync();
    await using var command = new NpgsqlCommand(sql, connection);
    return Convert.ToInt64(await command.ExecuteScalarAsync(), CultureInfo.InvariantCulture);
}

void Check(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

partial class Program { static int failures; }

static class Native
{
    [System.Runtime.InteropServices.DllImport("libc", CharSet = System.Runtime.InteropServices.CharSet.Ansi)]
    public static extern int setenv(string name, string value, int overwrite);
    [System.Runtime.InteropServices.DllImport("libc", CharSet = System.Runtime.InteropServices.CharSet.Ansi)]
    public static extern int unsetenv(string name);
}

sealed class FixedLocator(string dc) : IAdDcLocator
{
    public string Locate(bool forceRediscovery) => dc;
}

/// <summary>The real server calls, timed per batch (the ingest round trip: request, upsert, answer)</summary>
sealed class TimedServer(AdDiscoveryHttp server) : IAdScanServer
{
    public readonly List<double> Milliseconds = new();
    public void Send(AdBatch batch, CancellationToken ct)
    {
        var clock = Stopwatch.StartNew();
        server.Send(batch, ct);
        Milliseconds.Add(clock.Elapsed.TotalMilliseconds);
    }
    public void Fail(AdFailure failure, CancellationToken ct) => server.Fail(failure, ct);
}

/// <summary>The backend: the admin API with a session token, the agent API with the agent key</summary>
sealed class Api
{
    private readonly HttpClient _http;
    private readonly string _url;
    public readonly AdDiscoveryHttp Agent;

    public Api(string url, string agentKey)
    {
        _url = url.TrimEnd('/');
        _http = new HttpClient { Timeout = TimeSpan.FromMinutes(2) };
        Agent = new AdDiscoveryHttp(new HttpClient { Timeout = TimeSpan.FromMinutes(2) }, _url, agentKey);
    }

    public async Task LoginAsync()
    {
        const string password = "Samba-Test-Admin-2026!"; // the backend's ADMIN_PASSWORD in run.sh
        var login = await _http.PostAsJsonAsync($"{_url}/api/v1/auth/login", new { username = "admin", password });
        login.EnsureSuccessStatusCode();
        var token = (await login.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("access_token").GetString();
        _http.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", token);
    }

    public Task<AdPolicy> PolicyAsync(string node) => Agent.PolicyAsync(node, CancellationToken.None)!
        .ContinueWith(t => t.Result ?? throw new InvalidOperationException("no policy"));

    private async Task<JsonElement> Json(HttpResponseMessage response)
    {
        if (!response.IsSuccessStatusCode)
            throw new InvalidOperationException($"{response.RequestMessage?.RequestUri}: {(int)response.StatusCode} {await response.Content.ReadAsStringAsync()}");
        return await response.Content.ReadFromJsonAsync<JsonElement>();
    }

    public async Task<string> NodeAsync(string name) =>
        (await Json(await _http.GetAsync($"{_url}/api/v1/discovery/agent-nodes?q={name}")))
            .GetProperty("nodes").EnumerateArray().Single(n => n.GetProperty("nodeId").GetString() == name).GetProperty("id").GetString()!;

    public async Task<string> CreateSourceAsync(string[] nodes, string baseDn) =>
        (await Json(await _http.PostAsJsonAsync($"{_url}/api/v1/discovery/agent-sources",
            new { name = "example.test", nodeIds = nodes, baseDns = new[] { baseDn }, enabled = true })))
            .GetProperty("id").GetString()!;

    public async Task PatchSourceAsync(string id, object body) =>
        await Json(await _http.PatchAsJsonAsync($"{_url}/api/v1/discovery/agent-sources/{id}", body));

    public async Task ScanNowAsync(string id) =>
        await Json(await _http.PostAsync($"{_url}/api/v1/discovery/sources/{id}/scan", null));

    public async Task<JsonElement> AgentSourceAsync(string id) =>
        (await Json(await _http.GetAsync($"{_url}/api/v1/discovery/agent-sources")))
            .GetProperty("sources").EnumerateArray().Single(s => s.GetProperty("id").GetString() == id);

    public async Task<JsonElement> RequestPreviewAsync(object body) =>
        await Json(await _http.PostAsJsonAsync($"{_url}/api/v1/discovery/agent-sources/preview", body));

    public async Task<JsonElement> ReadPreviewAsync(string id) =>
        await Json(await _http.GetAsync($"{_url}/api/v1/discovery/agent-sources/preview/{id}"));

    public async Task<JsonElement> DeleteImpactAsync(string id) =>
        await Json(await _http.GetAsync($"{_url}/api/v1/discovery/sources/{id}/delete-impact"));

    public async Task DeleteSourceAsync(string id) =>
        await Json(await _http.DeleteAsync($"{_url}/api/v1/discovery/sources/{id}"));

    public async Task<JsonElement> SourceRowAsync(string id) =>
        (await Json(await _http.GetAsync($"{_url}/api/v1/discovery/sources")))
            .GetProperty("sources").EnumerateArray().Single(s => s.GetProperty("id").GetString() == id);

    public async Task<int> WithoutAgentAsync(string search) =>
        (await Json(await _http.GetAsync($"{_url}/api/v1/without-agent?source=ad&search={search}&include_stale=true")))
            .GetProperty("total").GetInt32();
}
